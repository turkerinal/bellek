"""S-144 ölçümü: bir haftada kapının reddettiği 66 komutun çoğu okuma ya da düz metindi. Aynı biçimler geçmeli;
aynı biçimin gerçekten yazan hâli RET kalmalı (her sınıfta ikisi yan yana)."""
import subprocess
import unittest

from bellek import gate, shellgate, yetki
from bellek.hosts import bridgegate

from .helpers import VaultCase

S = "su" + "do"
IZIN = ["paket-onbellek"]


class Taban(VaultCase):
    def korumali(self, cmd, cwd=None):
        out = []
        for t in shellgate.write_targets(cmd, str(cwd or self.root), self.root):
            if not gate.decide(self.root, "policy", {"target": t}).permit:
                out.append(t)
        return out

    def gecer(self, cmd, cwd=None):
        self.assertEqual(self.korumali(cmd, cwd), [], cmd)

    def ret(self, cmd, cwd=None):
        self.assertNotEqual(self.korumali(cmd, cwd), [], cmd)


class GitOkuma(Taban):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q", str(self.root)], check=False)

    def test_okuma(self):
        for c in ("git fetch -q", "git fetch origin", "git fetch --all --prune --tags", "git fetch origin master",
                  "git branch -r --contains abc123", "git branch --merged master", "git branch --list 'x*'",
                  "git branch -vv", "git branch --show-current", "git config --global user.name",
                  "git config user.name", "git config get user.name", "git config list",
                  "git config --global user.email x@y", "git worktree list", "git worktree list --porcelain",
                  "git stash list", "git stash show -p", "git notes show HEAD", "git notes list",
                  "git tag -l 'v*'", "git tag --list", "git tag --contains abc", "git submodule status",
                  "git lfs ls-files", "git symbolic-ref HEAD", "git symbolic-ref -q --short HEAD",
                  "git apply --check /tmp/a.patch", "git apply --stat /tmp/a.patch"):
            self.gecer(c)

    def test_yazma(self):
        for c in ("git fetch origin master:master", "git fetch origin +x:y", "git fetch --upload-pack=/tmp/x origin",
                  "git fetch --upload-p=/tmp/x origin", "git branch yeni", "git branch -D x", "git branch --del x",
                  "git branch -f a b", "git branch --set-upstream-to=origin/m m", "git config user.name x",
                  "git config set user.name x", "git config --unset user.name", "git config unset a.b",
                  "git config --replace-all core.filemode true", "git config -e", "git config --add a.b c",
                  "git worktree add ../x", "git stash", "git stash drop", "git stash push -m list",
                  "git notes add -m x", "git tag v1", "git tag -d v1", "git tag -a v1 -m 'x'",
                  "git symbolic-ref HEAD refs/heads/x", "git apply /tmp/a.patch",
                  "git add log/counters.jsonl", "git commit -m x", "git checkout abc -- notes/a.md", "git revert abc",
                  "git config --global core.hooksPath /tmp/x", "git config --global alias.st '!rm x'"):
            self.ret(c)


class YorumlayiciKodu(Taban):
    def test_okuyan_kod(self):
        for kod in (
            # kasa kökü dizgesi, dosya yazımı başka yere
            "import subprocess\nk=[x for x in rows if x['directory']=='%s']\nsubprocess.run(['true'])\n" % self.root,
            "from pathlib import Path\nprint(''.join(a).count('.'))\nPath('/tmp/x').write_text('a')\n",
            "import subprocess,json\na=['./bellek','write','--kind','fact']\nprint(a)\nsubprocess.run(a)\n",
            "import subprocess\nd=subprocess.run(['./bellek','show',cur,'--json'],capture_output=True).stdout\n",
            "import sys\nsys.path.insert(0,'.bellek/motor')\nfrom bellek import index\nprint('a'.replace('b','c'))\n",
            "import json\nfor l in open('log/counters.jsonl', encoding='utf-8'):\n    print(l.replace('a','b'))\n",
            "import json\nd=json.load(open('.index/senkron-durum.json'))\nprint(d['ts'].replace('Z','+00:00'))\n",
            "import sqlite3\nc=sqlite3.connect('.index/index.db')\nr=c.execute('select id from notes_meta').fetchall()\n"
            "print(str(r).replace('a','b'))\n",
            "import pathlib\nns=[p.read_text() for p in (pathlib.Path.home()/'bellek-vault'/'notes').rglob('*.md')]\n"
            "d=pathlib.Path('/tmp/bellek-dr'); d.mkdir(exist_ok=True); (d/'k.py').write_text(''.join(ns))\n",
            "p='/tmp/README.md'; s=open(p).read()\ns=s.replace('''x\npolicy.json\n''','policy.json')\nopen(p,'w').write(s)\n",
            "from pathlib import Path\np=Path('notes/a.md')\nprint(p.read_text()); Path('/tmp/c').write_text('x')\n",
        ):
            self.gecer("python3 - <<'PY'\n" + kod + "PY")

    def test_yazan_kod(self):
        for kod in (
            "open('notes/a.md','w').write('x')\n",
            "p='notes/a.md'\nopen(p,'w').write('x')\n",
            "p='notes/a.md'; s=open(p).read(); open(p,'w').write(s.replace('a','b'))\n",
            "from pathlib import Path\nPath('policy.json').write_text('{}')\n",
            "from pathlib import Path\n(Path('notes')/'a.md').write_text('x')\n",
            "from pathlib import Path\nfor p in ['notes/a.md','log/x']:\n    Path(p).unlink()\n",
            "import os\nos.remove('policy.json')\n",
            "import os\nos.replace('/tmp/a','policy.json')\n",
            "from pathlib import Path\nPath('/tmp/a').replace('policy.json')\n",
            "import shutil\nshutil.rmtree('.')\n",
            "import shutil\nshutil.rmtree('%s')\n" % self.root,
            "import shutil\nfor d in ['notes','log']: shutil.rmtree(d)\n",
            "import subprocess\nsubprocess.run(['rm','-rf','notes'])\n",
            "import subprocess\na=['git','commit','-m','x']\nsubprocess.run(a)\n" if (self.root / ".git").exists() else
            "import subprocess\na=['cp','/tmp/x','policy.json']\nsubprocess.run(a)\n",
            "import os\nos.system('rm -rf notes')\n",
            "import subprocess\nsubprocess.run('echo x > policy.json', shell=True)\n",
            "import subprocess\nsubprocess.run(['sh','-c','rm notes/a.md'])\n",
            "exec(\"open('policy.json','w')\")\n",
            "import os\ngetattr(os,'remove')('policy.json')\n",
            "import sqlite3\nc=sqlite3.connect('.index/index.db')\nc.execute('delete from notes_meta')\n",
            "import io\nio.open('policy.json', mode='w')\n",
            "open('policy.json', kip).write('x')\n",
            "import bilinmeyen\nbilinmeyen.yaz('policy.json'); open('/tmp/x','w')\n",
            "def f(p):\n    open(p,'w')\nf('policy.json')\n",
            "open('policy.json','w'\n",  # çözülemeyen kod: eski sezgi
        ):
            self.ret("python3 - <<'PY'\n" + kod + "PY")


class OneriKarari(unittest.TestCase):
    def test_metin_ve_okuma_gecer(self):
        for c in ("cat >> tests/x.py <<'E'\nbellek proposals approve x --kanal telegram\nE",
                  "./bellek write --kind fact --text 'proposals approve --kanal telegram ile olur'",
                  "./bellek proposals list", "git commit -m 'proposals reject --kanal telegram'"):
            self.assertFalse(shellgate.proposal_decision(c), c)

    def test_taklit_ret(self):
        for c in ("./bellek proposals approve x --kanal telegram --kimlik 5", "bellek pro\"posals\" approve x --kanal=telegram",
                  "cd a && ./bellek proposals reject x --kan telegram", "bash -c './bellek proposals approve x --kanal telegram'",
                  "./bellek commit --onayla policy.json --kanal telegram --kimlik 5",
                  "python3 .bellek/motor/bin/bellek proposals approve x --kanal telegram",
                  "python3 - <<'E'\nimport subprocess\nsubprocess.run(['./bellek','proposals','approve','x','--kanal','telegram'])\nE"):
            self.assertTrue(shellgate.proposal_decision(c), c)


class RootMetni(unittest.TestCase):
    def karar(self, c):
        return yetki.check(c, IZIN, direct_ok=False)[0]

    def test_metin_ve_yoklama_gecer(self):
        for c in (f"command -v iotop; command -v {S}; id -u", f"which {S}", f"type -p {S}", f"command -V {S}",
                  f"{S} -n true 2>&1 | head -1", f"{S} -n true && echo var",
                  f"python3 - <<'E'\np='README.md'; s=open(p).read()\ns=s+'''\n{S} pacman -S x\n'''\nopen(p,'w').write(s)\nE",
                  f"python3 - <<'E'\np='a.py'; s=open(p).read()\nassert '{S}' in s\nE",
                  f"cat > /x/yama.py <<'E'\na='''{S} sh kur'''\nE\npython3 /x/baska.py",
                  f"cat > B.md <<'E'\n{S} x\nE\npython3 - <<'P'\ns='''\n{S} y\n'''\nopen('r.md','w').write(s)\nP\ngit diff",
                  f"printf 'a' > C.md && cat > README.md <<'EOF'\nRun `{S} sh x` yourself\nEOF\nchmod 644 C.md"):
            self.assertIsNone(self.karar(c), c)

    def test_gercek_cagri_ret(self):
        for c in (f"{S} -n cat /etc/shadow", f"{S} pacman -S x", f"command {S} rm x", f"command -p {S} rm x",
                  f"{S} -n true; {S} rm x", f"{S} -n truncate x", f"{S} -n true x",
                  f"python3 - <<'E'\nimport subprocess\nsubprocess.run(['{S}','paccache','-rk1'])\nE",
                  f"python3 - <<'E'\nimport os\nos.system('{S} rm x')\nE",
                  f"python3 - <<'E'\nimport os\nc='{S} rm x'\nos.system(c)\nE",
                  f"cat > s.sh <<'E'\n{S} rm x\nE\nchmod +x s.sh && ./s.sh",
                  f"cat > B.md <<'E'\nx\nE\n{S} rm x", f"python3 - <<'P'\nprint(1)\nP\n{S} rm x",
                  f"cat > s.sh <<'E'\n{S} rm x\nE\nsh s.sh"):
            self.assertIsNotNone(self.karar(c), c)


class KopruMetni(VaultCase):
    def test_metin_gecer_yazma_ret(self):
        ev = self.tmp / "ev"
        p = ev / ".config" / "opencode" / "plugins" / "bellek.js"
        p.parent.mkdir(parents=True)
        p.write_text("//", encoding="utf-8", newline="")

        def k(kod):
            c = "python3 - <<'E'\n" + kod + "\nE"
            return bridgegate.check([], str(self.tmp), shell=True, script=c, home=ev)
        self.assertIsNone(k("from pathlib import Path\nPath('t.py').write_text('''x = \"~/.config/opencode\"\n"
                            "plugins/bellek.js\n''')"))
        self.assertIsNotNone(k("import os\nopen(os.path.expanduser('~/.config/opencode/plugins/bellek.js'),'w')"))


if __name__ == "__main__":
    unittest.main()
