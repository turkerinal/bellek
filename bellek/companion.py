"""Elle düzenlenen companion başlangıç şablonları (`pinned/`).

Kurulum boş `pinned/` klasörüne bunları yazar. İçe aktarma, içeriği hâlâ şablonla birebir
aynı olan dosyanın üzerine yazabilir (dokunulmamış şablon kullanıcı verisi değildir).
"""

COMPANION = {
    "Core.md": "# Core — kimlik\n\nKullanıcının hitabı, çalışma alanı ve beklentileri. Elle düzenlenir; her oturumun\nbaşında bağlama girer. Ajan yalnız kullanıcının doğrudan söylediğini ekler.\n\n- (henüz yok)\n",
    "Kurallar.md": "# Kurallar\n\nKullanıcının açık düzeltmeleri, her biri bir-iki satır ve tarihli. Tek projeye ait kural\nkayıt olarak yazılır: `bellek write --kind lesson --scope <proje> ...`.\n\n- (henüz yok)\n",
    # S-72: son oturumlar kartın "Son oturumlar" bölümünde türetilir; bu dosyada yalnız elle eklenen
    # açık kalan maddeler tutulur. Böylece pinned her oturumda bayat bir günlükle şişmez.
    "Last-Session.md": "# Son oturum\n\nSon oturumlar kartın `Son oturumlar` bölümünde gelir; burada yalnız elle eklenen açık kalan maddeler (en çok 3) tutulur.\n",
    "Threads.md": "# Açık konular\n\n## Aktif\n\n(henüz yok)\n\n## Kapanan\n",
}

# Kurulum sihirbazında Türkçe dışı bir dil seçilince yazılan şablonlar (dosya adları aynı kalır: motor onları adla bulur).
COMPANION_EN = {
    "Core.md": "# Core — identity\n\nHow to address the user, their field of work and expectations. Edited by hand; enters the\ncontext at the start of every session. The agent adds only what the user says directly.\n\n- (none yet)\n",
    "Kurallar.md": "# Rules\n\nThe user's explicit corrections, one or two dated lines each. A rule for a single project is written\nas a record: `bellek write --kind lesson --scope <project> ...`.\n\n- (none yet)\n",
    "Last-Session.md": "# Last session\n\nRecent sessions arrive in the card's `Recent sessions` section; only open items added by hand (at most 3) are kept here.\n",
    "Threads.md": "# Open threads\n\n## Active\n\n(none yet)\n\n## Closed\n",
}


def companion_for(dil: str | None, dil_adi: str | None = None) -> dict:
    """Seçilen dile göre başlangıç şablonları. `dil` verilmezse eski davranış (Türkçe, dil satırı yok).
    Dil satırı Core.md'ye yazılır: Core her oturumun kartına girer, ajan kullanıcıyla o dilde konuşur."""
    if not dil:
        return dict(COMPANION)
    if dil == "tr":
        out = dict(COMPANION)
        out["Core.md"] = out["Core.md"].replace("- (henüz yok)\n", "- Dil: kullanıcıyla **Türkçe** konuş (kurulumda seçildi).\n")
        return out
    out = dict(COMPANION_EN)
    ad = dil_adi or dil
    out["Core.md"] = out["Core.md"].replace(
        "- (none yet)\n", f"- Language: talk to the user in **{ad}** and write their records in {ad} (chosen at setup).\n")
    return out
