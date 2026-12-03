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
