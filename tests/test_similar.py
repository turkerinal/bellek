"""S-66: yazma anı benzerlik uyarısı ve gece turunun iki kademesi."""

import io
from contextlib import redirect_stdout
from unittest import mock

from bellek import cli, index, night, similar, textnorm, vault
from bellek import constants as C

from .helpers import NOW, ONAY_ANI, VaultCase, draft, merge_meta

BASE = "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."
NEAR = "Sunucu yedeği her gece saat ikide restic ile alınır."          # aynı olgu, biraz kısa
MID = "Sunucu yedeği her gece restic ile alınır."                    # Jaccard 0,625: orta kademe
OTHER = "Kullanıcı koyu temayı ve lacivert vurguyu tercih ediyor."       # alakasız


class WriteWarning(VaultCase):
    def test_similar_active_note_is_reported_but_written(self):
        a = self.w(draft(BASE))[0].id
        (r,) = self.w(draft(NEAR, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        self.assertEqual(r.status, "written")
        self.assertEqual([s["id"] for s in r.similar], [a])
        self.assertGreaterEqual(r.similar[0]["jaccard"], C.get("write_similar_jaccard"))

    def test_unrelated_note_has_no_warning(self):
        self.w(draft(BASE))
        (r,) = self.w(draft(OTHER))
        self.assertEqual(r.similar, [])

    def test_same_entity_attribute_update_is_not_a_warning(self):
        a = self.w(draft(BASE, entity="yedek", attribute="saat"))[0].id
        (r,) = self.w(draft(NEAR, entity="yedek", attribute="saat"), now="2026-11-12T13:00:00Z")
        self.assertEqual(r.superseded, [a])
        self.assertEqual(r.similar, [])  # eski kayıt zaten kapandı; çift uyarı olmaz

    def test_explicit_supersedes_is_not_a_warning(self):
        a = self.w(draft(BASE))[0].id
        (r,) = self.w(draft(NEAR, supersedes=[a]), now="2026-11-12T13:00:00Z")
        self.assertEqual(r.similar, [])

    def test_other_kind_scope_and_episode_are_not_compared(self):
        self.w(draft(BASE, kind="fact"))
        self.assertEqual(self.w(draft(NEAR, kind="preference"))[0].similar, [])
        self.assertEqual(self.w(draft(NEAR, kind="fact", scope="proje:x"))[0].similar, [])
        self.w(draft(BASE, kind="episode"))
        self.assertEqual(self.w(draft(NEAR, kind="episode"))[0].similar, [])

    def test_automatic_paths_do_not_warn(self):
        self.w(draft(BASE))
        (r,) = self.w(draft(NEAR, authored_by="import", source={"type": "file", "ref": "x"}))
        self.assertEqual(r.similar, [])

    def test_archived_note_is_not_a_candidate(self):
        a = self.w(draft(BASE))[0].id
        self.w(vault.Draft(kind="decision", text="eski kayıt arşivlendi", source={"type": "tool", "ref": "t"},
                           extra={"action": "archive", "target": a, "reason_code": "x"}))
        self.assertEqual(self.w(draft(NEAR))[0].similar, [])

    def test_cli_output_names_the_similar_note(self):
        a = self.w(draft(BASE))[0].id
        (r,) = self.w(draft(NEAR, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        out = cli._similar_note(r)
        self.assertIn("benzer aktif kayıt", out)
        self.assertIn(a, out)
        self.assertEqual(cli._similar_note(vault.WriteResult("noop")), "")

    def test_similarity_failure_never_blocks_write(self):
        self.w(draft(BASE))
        with mock.patch.object(similar, "nearest", side_effect=RuntimeError("boom")):
            (r,) = self.w(draft(NEAR, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        self.assertEqual(r.status, "written")
        self.assertEqual(r.similar, [])


class NightTiers(VaultCase):
    def _states(self):
        conn = index.connect(self.root)
        try:
            return index.validity(conn)
        finally:
            conn.close()

    def test_mid_band_pair_makes_no_proposal_and_does_not_auto_archive(self):
        # S-177: orta bant insan onaylı `merge` önerisi üretmez; bu çifti LLM denetimi kendiliğinden çözer.
        a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        j = similar.jaccard(textnorm.term_set(BASE), textnorm.term_set(MID))
        self.assertTrue(C.get("dup_review_jaccard") <= j < C.get("dup_jaccard"), j)
        self.assertGreaterEqual(j, C.get("llm_candidate_jaccard"))  # LLM denetiminin aday kümesinde
        res = night.run(self.root, "2026-11-12T14:00:00Z")
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["proposed"], [])
        self.assertEqual(night.list_proposals(self.root), [])
        st = self._states()
        self.assertEqual((st[a], st[b]), ("active", "active"))

    def _merge_meta(self, a, b, pid="dup-review-elle"):
        return merge_meta(self.root, a, b, pid)

    def test_legacy_open_merge_proposal_is_closed_without_touching_notes(self):
        a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        self.assertTrue(night._write_proposal(self.root, self._merge_meta(a, b), "# eski\n"))
        self.assertEqual(len(night.list_proposals(self.root)), 1)
        night.run(self.root, "2026-11-12T14:00:00Z")
        self.assertEqual(night.list_proposals(self.root), [])
        self.assertTrue((self.root / "proposals" / ".expired" / "dup-review-elle.md").exists())
        st = self._states()
        self.assertEqual((st[a], st[b]), ("active", "active"))

    def test_approved_merge_archives_older_as_merged(self):
        a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        meta = self._merge_meta(a, b, pid="elle-birlestir")
        ok, why = night.gate_check(self.root, meta, "2026-11-12T15:00:00Z")
        self.assertTrue(ok, why)
        res = night.apply(self.root, meta, "2026-11-12T15:00:00Z", authored_by="user")
        self.assertTrue(all(r.status == "written" for r in res))
        self.assertEqual(self._states()[a], "archived")
        conn = index.connect(self.root)
        try:
            codes = [r[0] for r in conn.execute("SELECT reason_code FROM notes_meta WHERE action='archive'")]
        finally:
            conn.close()
        self.assertTrue(any(c and c.startswith("merged_into:") for c in codes), codes)

    def test_unrelated_notes_produce_no_proposal(self):
        self.w(draft(BASE))
        self.w(draft(OTHER))
        res = night.run(self.root, "2026-11-12T14:00:00Z")
        self.assertEqual(res["proposed"], [])

    def test_high_tier_still_auto_archives(self):
        a = self.w(draft("Sunucu yedeği her gece saat ikide alınır."))[0].id
        self.w(draft("Sunucu yedeği her gece saat ikide alınır!", source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        res = night.run(self.root, "2026-11-12T14:00:00Z")
        self.assertEqual(len(res["applied"]), 1)
        self.assertEqual(self._states()[a], "archived")

    def test_dry_run_reports_both_tiers(self):
        self.w(draft(BASE))
        self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        res = night.run(self.root, "2026-11-12T14:00:00Z", dry_run=True)
        self.assertEqual(res["duplicates"], [])
        self.assertEqual(len(res["review"]), 1)


class Thresholds(VaultCase):
    def test_tier_ordering_invariant(self):
        self.assertLess(C.get("dup_review_jaccard"), C.get("dup_jaccard"))
        self.assertLessEqual(C.get("write_similar_jaccard"), C.get("dup_review_jaccard"))


class ApproveFlow(VaultCase):
    """`proposals approve` uçtan uca: karar yazılır, eski kayıt gerçekten arşivlenir (önceden sessizce boşa gidiyordu)."""

    def _states(self):
        conn = index.connect(self.root)
        try:
            return index.validity(conn)
        finally:
            conn.close()

    def test_cli_approve_archives_and_closes_proposal(self):
        import argparse
        a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        self.assertTrue(night._write_proposal(self.root, merge_meta(self.root, a, b, "elle-birlestir"), "# elle\n"))
        (meta, _), = night.list_proposals(self.root)
        args = argparse.Namespace(vault=str(self.root), op="approve", id=meta["id"], reason="aynı olgu", cmd="proposals",
                                  json=False, session="")
        with mock.patch.object(cli.context, "_interactive_human", return_value=True), \
                mock.patch.object(cli.context, "find_vault", return_value=self.root), \
                mock.patch.object(cli.context, "utcnow", return_value=ONAY_ANI), \
                mock.patch.object(cli.context, "_autocommit"), redirect_stdout(io.StringIO()):
            code = cli.cmd_proposals(args)
        self.assertEqual(code, 0)
        self.assertEqual(self._states()[a], "archived")
        self.assertEqual(night.list_proposals(self.root), [])
