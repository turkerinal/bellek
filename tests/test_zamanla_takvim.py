"""Zamanlanmış görev takvimi: doğrulama, planlı anlar (yaz saati dahil) ve üç zamanlayıcının biçimi."""

import os
import shutil
import subprocess
import time
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from unittest import mock

from bellek.hosts import zamanla_takvim as T

GUNLUK = {"tur": "gunluk", "saatler": ["09:00", "18:00"]}
HAFTALIK = {"tur": "haftalik", "gunler": [0, 3], "saatler": ["06:30"]}
SAATLIK = {"tur": "aralik", "her_dk": 60}
TEK = {"tur": "tek", "zaman": "2026-12-26T09:00"}


def d(s):
    return datetime.fromisoformat(s)


class Dogrulama(unittest.TestCase):
    def test_duzenler(self):
        self.assertEqual(T.dogrula({"tur": "gunluk", "saatler": ["18:00", "09:00", "18:00"]}), GUNLUK)
        self.assertEqual(T.dogrula({"tur": "haftalik", "gunler": [3, 0, 3], "saatler": ["06:30"]}), HAFTALIK)

    def test_reddeder(self):
        for t in (None, {}, {"tur": "x"}, {"tur": "gunluk"}, {"tur": "gunluk", "saatler": []},
                  {"tur": "gunluk", "saatler": "09:00"}, {"tur": "gunluk", "saatler": ["9:00"]},
                  {"tur": "gunluk", "saatler": ["24:00"]}, {"tur": "gunluk", "saatler": ["09:00\n"]},
                  {**GUNLUK, "her_dk": 60}, {"tur": "haftalik", "gunler": [7], "saatler": ["09:00"]},
                  {"tur": "haftalik", "gunler": [], "saatler": ["09:00"]},
                  {"tur": "haftalik", "gunler": [True], "saatler": ["09:00"]},
                  {"tur": "aralik", "her_dk": 14}, {"tur": "aralik", "her_dk": 1441}, {"tur": "aralik", "her_dk": "60"},
                  {"tur": "tek", "zaman": "2026-02-30T09:00"}, {"tur": "tek", "zaman": "2026-12-26"}):
            with self.subTest(t), self.assertRaises(T.TakvimError):
                T.dogrula(t)

    def test_secenekler(self):
        self.assertEqual(T.olustur(saat="09:00, 18:00"), GUNLUK)
        self.assertEqual(T.olustur(saat="06:30", gun="pzt,Perşembe"), HAFTALIK)
        self.assertEqual(T.olustur(saat="06:30", gun="çar,car,paz")["gunler"], [2, 6])
        self.assertEqual(T.olustur(her_dk=60), SAATLIK)
        self.assertEqual(T.olustur(saat="09:00", tarih="2026-12-26"), TEK)
        for k in ({}, {"saat": "09:00", "her_dk": 60}, {"her_dk": 60, "gun": "pzt"}, {"her_dk": 60, "tarih": "2026-12-26"},
                  {"saat": "09:00", "gun": "xyz"}, {"saat": "09:00,"}, {"saat": "09:00,10:00", "tarih": "2026-12-26"},
                  {"saat": "09:00", "gun": "pzt", "tarih": "2026-12-26"}, {"saat": "09:00", "tarih": "26.12.2026"}):
            with self.subTest(k), self.assertRaises(T.TakvimError):
                T.olustur(**k)

    def test_metin(self):
        self.assertEqual([T.metin(t) for t in (GUNLUK, HAFTALIK, SAATLIK, TEK)],
                         ["her gün 09:00, 18:00", "Pzt, Per 06:30", "her 60 dk", "2026-12-26 09:00 (tek sefer)"])


class Anlar(unittest.TestCase):
    def esit(self, t, simdi, son, sonra):
        self.assertEqual(T.beklenen_son(t, d(simdi)), son and d(son))
        self.assertEqual(T.sonraki(t, d(simdi)), sonra and d(sonra))

    def test_gunluk(self):
        self.esit(GUNLUK, "2026-12-25T08:59", "2026-12-24T18:00", "2026-12-25T09:00")
        self.esit(GUNLUK, "2026-12-25T09:00", "2026-12-25T09:00", "2026-12-25T18:00")  # simdi dahil / sonra
        self.esit(GUNLUK, "2026-12-31T18:01", "2026-12-31T18:00", "2027-01-01T09:00")

    def test_haftalik(self):  # 2026-12-24 Perşembe
        self.esit(HAFTALIK, "2026-12-25T12:00", "2026-12-24T06:30", "2026-12-28T06:30")
        tek_gun = {"tur": "haftalik", "gunler": [3], "saatler": ["06:30"]}
        self.esit(tek_gun, "2026-12-24T06:29", "2026-12-17T06:30", "2026-12-24T06:30")
        self.esit(tek_gun, "2026-12-24T06:30", "2026-12-24T06:30", "2026-12-31T06:30")

    def test_aralik_gece_yarisindan_sayar(self):
        self.esit(SAATLIK, "2026-12-25T12:20", "2026-12-25T12:00", "2026-12-25T13:00")
        yuz = {"tur": "aralik", "her_dk": 100}
        self.esit(yuz, "2026-12-25T23:30", "2026-12-25T23:20", "2026-12-26T00:00")
        self.esit({"tur": "aralik", "her_dk": 1440}, "2026-12-25T12:00", "2026-12-25T00:00", "2026-12-26T00:00")

    def test_tek(self):
        self.esit(TEK, "2026-12-26T08:59", None, "2026-12-26T09:00")
        self.esit(TEK, "2026-12-26T09:00", "2026-12-26T09:00", None)

    def test_saat_farkli_simdi_yerele_cevrilir(self):
        yerel = d("2026-12-25T10:00")
        utc = yerel.astimezone(timezone.utc)
        a = T.beklenen_son(GUNLUK, utc)
        self.assertIsNotNone(a.tzinfo)
        self.assertEqual(a.timestamp(), d("2026-12-25T09:00").timestamp())


@unittest.skipUnless(hasattr(time, "tzset"), "saat dilimi süreç içinde değiştirilemiyor")
class YazSaati(unittest.TestCase):
    """Berlin 2026: 29 Mart 02:00→03:00, 25 Ekim 03:00→02:00."""

    def setUp(self):
        env = mock.patch.dict(os.environ, {"TZ": "Europe/Berlin"})
        env.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(env.stop)
        if datetime(2026, 7, 1).astimezone().utcoffset() != timedelta(hours=2):
            self.skipTest("saat dilimi verisi yok")

    def test_atlanan_saat_ileri_kayar_gun_kaybolmaz(self):
        t = {"tur": "gunluk", "saatler": ["02:30"]}
        self.assertEqual(T.sonraki(t, d("2026-03-28T12:00")), d("2026-03-29T03:30"))
        self.assertEqual(T.beklenen_son(t, d("2026-03-29T12:00")), d("2026-03-29T03:30"))
        self.assertEqual(T.sonraki(t, d("2026-03-29T03:30")), d("2026-03-30T02:30"))
        with self.assertRaises(T.TakvimError):
            T.olustur(saat="02:30", tarih="2026-03-29")

    def test_yinelenen_saat_yalniz_ilkinde(self):
        t = {"tur": "gunluk", "saatler": ["02:30"]}
        self.assertEqual(T.sonraki(t, d("2026-10-24T12:00")).timestamp(), datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc).timestamp())
        ikinci = datetime(2026, 10, 25, 1, 40, tzinfo=timezone.utc)  # 02:40, ikinci kez
        self.assertEqual(T.beklenen_son(t, ikinci).timestamp(), datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc).timestamp())
        self.assertEqual(T.sonraki(t, ikinci).timestamp(), d("2026-10-26T02:30").timestamp())

    def test_gun_icinde_saat_ayni_kalir(self):
        for simdi, beklenen in (("2026-03-28T20:00", "2026-03-29T09:00+02:00"), ("2026-10-24T20:00", "2026-10-25T09:00+01:00")):
            self.assertEqual(T.sonraki(GUNLUK, d(simdi)).timestamp(), d(beklenen).timestamp())


class Bicimler(unittest.TestCase):
    def test_systemd(self):
        self.assertEqual(T.systemd_satirlari(GUNLUK), ["OnCalendar=*-*-* 09,18:00:00", "Persistent=true"])
        self.assertEqual(T.systemd_satirlari({"tur": "gunluk", "saatler": ["09:05", "18:30"]}),
                         ["OnCalendar=*-*-* 09:05:00", "OnCalendar=*-*-* 18:30:00", "Persistent=true"])
        self.assertEqual(T.systemd_satirlari(HAFTALIK), ["OnCalendar=Mon,Thu *-*-* 06:30:00", "Persistent=true"])
        self.assertEqual(T.systemd_satirlari({"tur": "aralik", "her_dk": 30}),
                         ["OnCalendar=*-*-* *:00:00", "OnCalendar=*-*-* *:30:00", "Persistent=true"])
        self.assertEqual(T.systemd_satirlari(TEK), ["OnCalendar=2026-12-26 09:00:00", "Persistent=true"])

    def test_launchd(self):
        self.assertEqual(T.launchd(HAFTALIK)["StartCalendarInterval"],
                         [{"Weekday": 1, "Hour": 6, "Minute": 30}, {"Weekday": 4, "Hour": 6, "Minute": 30}])
        self.assertEqual(T.launchd({"tur": "haftalik", "gunler": [6], "saatler": ["06:30"]})["StartCalendarInterval"]["Weekday"], 0)
        self.assertEqual(T.launchd(SAATLIK), {"StartCalendarInterval": {"Minute": 0}})
        self.assertEqual(len(T.launchd({"tur": "aralik", "her_dk": 90})["StartCalendarInterval"]), 16)
        self.assertEqual(T.launchd(TEK)["StartCalendarInterval"], {"Month": 12, "Day": 26, "Hour": 9, "Minute": 0})

    def test_windows(self):
        def kok(t):
            return ET.fromstring(f"<T>{T.schtasks_xml(t)}</T>")
        self.assertEqual([e.text for e in kok(GUNLUK).iter("StartBoundary")], ["2026-01-01T09:00:00", "2026-01-01T18:00:00"])
        self.assertEqual([e.tag for e in kok(HAFTALIK).find(".//DaysOfWeek")], ["Monday", "Thursday"])
        a = kok({"tur": "aralik", "her_dk": 100})
        self.assertEqual((a.find(".//Interval").text, a.find(".//Duration").text), ("PT100M", "PT1401M"))
        self.assertIsNone(kok({"tur": "aralik", "her_dk": 1440}).find(".//Repetition"))
        self.assertEqual(kok(TEK).find("TimeTrigger/StartBoundary").text, "2026-12-26T09:00:00")

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze yok")
    def test_systemd_ayni_anlari_hesaplar(self):
        """Bizim `sonraki` ile systemd'nin hesabı aynı."""
        simdi = datetime(2026, 12, 25, 12, 10)
        for t in (GUNLUK, HAFTALIK, SAATLIK, TEK, {"tur": "aralik", "her_dk": 15}, {"tur": "aralik", "her_dk": 100}):
            anlar = []
            for s in T.systemd_satirlari(t)[:-1]:
                r = subprocess.run(["systemd-analyze", "calendar", f"--base-time={simdi:%Y-%m-%d %H:%M:%S}", s.partition("=")[2]],
                                   capture_output=True, text=True, encoding="utf-8",
                                   env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
                if "base-time" in r.stderr:
                    self.skipTest("eski systemd")
                self.assertEqual(r.returncode, 0, r.stderr)
                satir = next(x for x in r.stdout.splitlines() if "Next elapse" in x)
                anlar.append(datetime.strptime(" ".join(satir.split()[3:5]), "%Y-%m-%d %H:%M:%S"))
            with self.subTest(t):
                self.assertEqual(min(anlar), T.sonraki(t, simdi))


if __name__ == "__main__":
    unittest.main()
