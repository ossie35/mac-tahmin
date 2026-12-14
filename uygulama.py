import difflib
import json
import math
import os
import re
import time
import unicodedata
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

def anahtar_oku():
    # GitHub'da gizli kasadan, bilgisayarında anahtar.txt dosyasından okunur
    anahtar = os.environ.get("FOOTBALL_KEY")
    if anahtar:
        return anahtar.strip()
    with open("anahtar.txt", encoding="utf-8") as f:
        return f.read().strip()


ANAHTAR = anahtar_oku()
K = 20
KUPON_ADEDI = 10      # liglerden (Şampiyonlar Ligi hariç) oluşturulacak kupon sayısı
CL_KUPON_ADEDI = 3    # Şampiyonlar Ligi kupon sayısı
GUN_PENCERE = 7       # kuponlar için bugünden itibaren kaç gün ilerideki maçlara bakılsın
KARADAG = ZoneInfo("Europe/Podgorica")
GECMIS_DOSYA = "kupon_gecmisi.json"
SONUCLAR = {}

LIGLER = {
    "PL": "Premier Lig",
    "PD": "La Liga",
    "SA": "Serie A",
    "BL1": "Bundesliga",
    "CL": "Şampiyonlar Ligi",
    "TR1": "Süper Lig",
}


BAYRAK = {"PL": "gb-eng", "PD": "es", "SA": "it", "BL1": "de", "CL": "eu", "TR1": "tr"}

# Süper Lig football-data.org'un ücretsiz planında yok. ESPN'in açık API'si kullanılır (anahtar ve kredi gerekmez).
ESPN_LIGLER = {"TR1": "tur.1"}
ESPN_ADRES = "https://site.api.espn.com/apis"


def poisson(k, ort):
    return math.exp(-ort) * ort**k / math.factorial(k)


def olasiliklar(ev_xg, dep_xg):
    p1 = px = p2 = ust = ust15 = 0
    for e in range(11):
        for d in range(11):
            p = poisson(e, ev_xg) * poisson(d, dep_xg)
            if e > d:
                p1 += p
            elif e == d:
                px += p
            else:
                p2 += p
            if e + d >= 3:
                ust += p
            if e + d >= 2:
                ust15 += p
    kg = (1 - math.exp(-ev_xg)) * (1 - math.exp(-dep_xg))
    return p1, px, p2, ust15, ust, kg


def espn_istek(lig, tarihler):
    # tarihler: "20261201" ya da "20261201-20261207". Başarısızsa None döner.
    adres = f"{ESPN_ADRES}/site/v2/sports/soccer/{lig}/scoreboard"
    try:
        yanit = requests.get(adres, params={"dates": tarihler}, timeout=30)
        if yanit.status_code != 200:
            return None
        return yanit.json().get("events", [])
    except Exception:
        return None


def espn_maclar(kod):
    # ESPN'den sezonun maçlarını football-data.org biçimine çevirir
    lig = ESPN_LIGLER[kod]
    bugun = datetime.now(ZoneInfo("UTC")).date()
    yil = bugun.year if bugun.month >= 7 else bugun.year - 1
    gun = datetime(yil, 8, 1).date()
    son_gun = bugun + timedelta(days=60)
    olaylar = {}
    hatali = 0
    while gun <= son_gun:
        bitis = min(gun + timedelta(days=6), son_gun)
        liste = espn_istek(lig, f"{gun:%Y%m%d}-{bitis:%Y%m%d}")
        if liste is None:
            # aralık çalışmadıysa gün gün dene
            liste = []
            g = gun
            while g <= bitis:
                gunluk = espn_istek(lig, f"{g:%Y%m%d}")
                if gunluk is None:
                    hatali += 1
                else:
                    liste += gunluk
                g += timedelta(days=1)
        for e in liste:
            olaylar[e["id"]] = e
        gun = bitis + timedelta(days=1)
    print("ESPN toplam maç:", len(olaylar), "| hatalı istek:", hatali)
    maclar = []
    for e in olaylar.values():
        try:
            rek = e["competitions"][0]["competitors"]
            ev = next(c for c in rek if c["homeAway"] == "home")
            dep = next(c for c in rek if c["homeAway"] == "away")
            durum = e["status"]["type"]
            if durum.get("completed"):
                d = "FINISHED"
            elif durum.get("state") == "pre":
                d = "TIMED"
            else:
                continue

            def takim(c):
                t = c["team"]
                return {
                    "name": t.get("displayName") or t.get("name"),
                    "shortName": t.get("shortDisplayName") or t.get("displayName"),
                    "crest": t.get("logo", ""),
                }

            skor_ev = int(ev["score"]) if d == "FINISHED" else None
            skor_dep = int(dep["score"]) if d == "FINISHED" else None
            maclar.append({
                "id": 10**9 + int(e["id"]),
                "status": d,
                "utcDate": e["date"].replace("Z", "+00:00") if e["date"].endswith("Z") else e["date"],
                "homeTeam": takim(ev),
                "awayTeam": takim(dep),
                "score": {"fullTime": {"home": skor_ev, "away": skor_dep}},
            })
        except Exception as hata:
            print("ESPN maçı atlandı:", hata)
    maclar.sort(key=lambda m: m["utcDate"])
    return maclar


def lig_maclari(kod):
    if kod in ESPN_LIGLER:
        veri = {}
        maclar = espn_maclar(kod)
    else:
        adres = f"https://api.football-data.org/v4/competitions/{kod}/matches"
        veri = requests.get(adres, headers={"X-Auth-Token": ANAHTAR}).json()
        maclar = veri.get("matches", [])
    biten = [m for m in maclar if m["status"] == "FINISHED"]
    if not biten:
        print("Veri alınamadı:", kod, veri)
        return []

    for m in biten:
        SONUCLAR[m["id"]] = (m["score"]["fullTime"]["home"], m["score"]["fullTime"]["away"])

    ev_gol = sum(m["score"]["fullTime"]["home"] for m in biten)
    dep_gol = sum(m["score"]["fullTime"]["away"] for m in biten)
    ort_ev = ev_gol / len(biten)
    ort_dep = dep_gol / len(biten)
    ort_takim = (ort_ev + ort_dep) / 2

    attik = {}
    yedik = {}
    oynadi = {}
    for m in biten:
        ev = m["homeTeam"]["name"]
        dep = m["awayTeam"]["name"]
        eg = m["score"]["fullTime"]["home"]
        dg = m["score"]["fullTime"]["away"]
        for takim, at, ye in [(ev, eg, dg), (dep, dg, eg)]:
            attik[takim] = attik.get(takim, 0) + at
            yedik[takim] = yedik.get(takim, 0) + ye
            oynadi[takim] = oynadi.get(takim, 0) + 1

    guc = {}
    for t in oynadi:
        h = (attik[t] + K * ort_takim) / (oynadi[t] + K) / ort_takim
        s = (yedik[t] + K * ort_takim) / (oynadi[t] + K) / ort_takim
        guc[t] = (h, s)

    sonuc = []
    simdi_utc = datetime.now(ZoneInfo("UTC"))
    gelecek = [m for m in maclar if m["status"] in ("TIMED", "SCHEDULED") and datetime.fromisoformat(m["utcDate"]) > simdi_utc][:10]
    for m in gelecek:
        ev = m["homeTeam"]["name"]
        dep = m["awayTeam"]["name"]
        if ev not in guc or dep not in guc:
            continue
        ev_xg = ort_ev * guc[ev][0] * guc[dep][1]
        dep_xg = ort_dep * guc[dep][0] * guc[ev][1]
        p1, px, p2, ust15, ust, kg = olasiliklar(ev_xg, dep_xg)
        sonuc.append({
            "id": m["id"],
            "zaman": datetime.fromisoformat(m["utcDate"]).astimezone(KARADAG),
            "lig": LIGLER[kod],
            "bayrak": BAYRAK[kod],
            "ev": m["homeTeam"],
            "dep": m["awayTeam"],
            "a": round(p1 * 100),
            "b": round(px * 100),
            "c": round(p2 * 100),
            "ust15": round(ust15 * 100),
            "ust": round(ust * 100),
            "kg": round(kg * 100),
            "ev_xg": ev_xg,
            "dep_xg": dep_xg,
        })
    return sonuc


def takim_blogu(takim):
    ad = takim.get("shortName") or takim["name"]
    return f"<div class='takim'><img src='{takim.get('crest', '')}' alt=''><div>{ad}</div></div>"


def renkler(degerler):
    sirali = sorted(range(len(degerler)), key=lambda i: -degerler[i])
    palet = ["yesil", "sari", "kirmizi"] if len(degerler) == 3 else ["yesil", "kirmizi"]
    sonuc = [None] * len(degerler)
    for sira, i in enumerate(sirali):
        sonuc[i] = palet[sira]
    return sonuc


GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


def gun_etiketi(z):
    return z.strftime("%d.%m") + " " + GUNLER[z.weekday()]


def sonuc_kutulari(a, b, c):
    r = renkler([a, b, c])
    html = "<div class='sonuc'>"
    for etiket, y, renk in zip(["1", "X", "2"], [a, b, c], r):
        html += f"<div class='sutun'><div class='etiket'>{etiket}</div><div class='kutu buyuk {renk}'>%{y}</div></div>"
    return html + "</div>"


def market_kutulari(liste):
    html = "<div class='marketler'>"
    for baslik, y in liste:
        r = renkler([y, 100 - y])
        html += f"<div class='sutun panel'><div class='etiket'>{baslik}</div>"
        html += f"<div class='cift'><div class='kutu {r[0]}'>%{y}</div><div class='kutu {r[1]}'>%{100 - y}</div></div></div>"
    return html + "</div>"


def kart_yap(s):
    saat = s["zaman"].strftime("%H:%M")
    gun = gun_etiketi(s["zaman"])
    bayrak = f"https://flagcdn.com/w40/{s['bayrak']}.png"
    kart = f"<div class='kart' data-lig='{s['lig']}' data-bas='{int(s['zaman'].timestamp() * 1000)}'>"
    kart += f"<div class='ust'><span class='lig'><img src='{bayrak}' alt=''>{s['lig']}</span><span class='yildiz' onclick='yildiz(this)'>☆</span></div>"
    kart += f"<div class='orta'>{takim_blogu(s['ev'])}<div class='saat'><span class='gun'>{gun}</span><b>{saat}</b><small>vs</small></div>{takim_blogu(s['dep'])}</div>"
    kart += sonuc_kutulari(s["a"], s["b"], s["c"])
    kart += market_kutulari([("1,5 ÜST", s["ust15"]), ("2,5 ÜST", s["ust"]), ("KG VAR", s["kg"])])
    kart += "</div>\n"
    return kart


def en_iyi(s):
    ms = max([("MS 1", s["a"]), ("MS X", s["b"]), ("MS 2", s["c"])], key=lambda x: x[1])
    au = max(
        [("1,5 Üst", s["ust15"]), ("1,5 Alt", 100 - s["ust15"]), ("2,5 Üst", s["ust"]), ("2,5 Alt", 100 - s["ust"])],
        key=lambda x: x[1],
    )
    kg = max([("KG Var", s["kg"]), ("KG Yok", 100 - s["kg"])], key=lambda x: x[1])
    return {"ms": ms, "au": au, "kg": kg}


def kuponlari_kur(maclar, adet=3):
    bilgi = [en_iyi(m) for m in maclar]
    kalan = list(range(len(maclar)))
    kuponlar = []
    for _ in range(adet):
        en_p, en = -1, None
        # her kuponun maçları aynı günde olmalı: önce günlere böl
        gunler = {}
        for i in kalan:
            gunler.setdefault(maclar[i]["zaman"].astimezone(KARADAG).date(), []).append(i)
        for gun_maclari in gunler.values():
            if len(gun_maclari) < 3:
                continue
            for i in gun_maclari:
                for j in gun_maclari:
                    if j == i:
                        continue
                    for k in gun_maclari:
                        if k in (i, j):
                            continue
                        p = bilgi[i]["ms"][1] * bilgi[j]["au"][1] * bilgi[k]["kg"][1] / 10000
                        if p > en_p:
                            en_p, en = p, (i, j, k)
        if en is None:
            break
        i, j, k = en
        bacaklar = [(maclar[i], bilgi[i]["ms"]), (maclar[j], bilgi[j]["au"]), (maclar[k], bilgi[k]["kg"])]
        bacaklar.sort(key=lambda b: b[0]["zaman"])
        kuponlar.append((bacaklar, en_p))
        kalan = [x for x in kalan if x not in en]
    return kuponlar


def ad(takim):
    return takim.get("shortName") or takim["name"]


def kutu_rengi(y):
    if y >= 70:
        return "yesil"
    if y >= 50:
        return "sari"
    return "kirmizi"


def bacak_tuttu(tahmin, eg, dg):
    toplam = eg + dg
    kurallar = {
        "MS 1": eg > dg,
        "MS X": eg == dg,
        "MS 2": eg < dg,
        "1,5 Üst": toplam >= 2,
        "1,5 Alt": toplam <= 1,
        "2,5 Üst": toplam >= 3,
        "2,5 Alt": toplam <= 2,
        "KG Var": eg > 0 and dg > 0,
        "KG Yok": eg == 0 or dg == 0,
    }
    return kurallar[tahmin]


def gecmis_oku():
    try:
        with open(GECMIS_DOSYA, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"parti": 0, "kuponlar": []}


def gecmis_yaz(gecmis):
    with open(GECMIS_DOSYA, "w", encoding="utf-8") as f:
        json.dump(gecmis, f, ensure_ascii=False, indent=1)


def sonuclari_isle(gecmis):
    simdi = datetime.now(KARADAG)
    for k in gecmis["kuponlar"]:
        for b in k["bacaklar"]:
            if b["sonuc"] is not None:
                continue
            if b["id"] in SONUCLAR:
                eg, dg = SONUCLAR[b["id"]]
                b["sonuc"] = bool(bacak_tuttu(b["tahmin"], eg, dg))
                b["skor"] = f"{eg}-{dg}"
            elif simdi - datetime.fromisoformat(b["zaman"]) > timedelta(days=10):
                b["sonuc"] = "iptal"


def kupon_durumu(k):
    sonuclar = [b["sonuc"] for b in k["bacaklar"]]
    if any(x is False for x in sonuclar):
        return "tutmadi"
    if any(x == "iptal" for x in sonuclar):
        return "iptal"
    if all(x is True for x in sonuclar):
        return "tuttu"
    return "bekliyor"


def kupon_bitti(k):
    return all(b["sonuc"] is not None for b in k["bacaklar"])


def yeni_parti_gerekirse(gecmis, maclar, grup="Genel", adet=3):
    kuponlar = gecmis["kuponlar"]
    mevcut = [k for k in kuponlar if k.get("grup", "Genel") == grup]
    if mevcut and not all(kupon_bitti(k) for k in mevcut):
        return
    yeni = kuponlari_kur(maclar, adet)
    if not yeni:
        return
    gecmis["parti"] = gecmis.get("parti", 0) + 1
    simdi = datetime.now(KARADAG).isoformat(timespec="minutes")
    for no, (bacaklar, p) in enumerate(yeni, 1):
        kuponlar.append({
            "parti": gecmis["parti"],
            "grup": grup,
            "no": no,
            "olusturma": simdi,
            "toplam": round(p, 1),
            "bacaklar": [
                {
                    "id": m["id"],
                    "lig": m["lig"],
                    "ev": ad(m["ev"]),
                    "dep": ad(m["dep"]),
                    "zaman": m["zaman"].isoformat(),
                    "tahmin": t,
                    "yuzde": y,
                    "sonuc": None,
                }
                for m, (t, y) in bacaklar
            ],
        })


ORAN_DOSYA = "oranlar.json"
ORAN_ARALIK_SAAT = 14  # oranlar en fazla bu kadar saatte bir yenilenir (kredi tasarrufu)
ORAN_SITE = "pinnacle"
ODDS_LIG = {
    "PL": "soccer_epl",
    "PD": "soccer_spain_la_liga",
    "SA": "soccer_italy_serie_a",
    "BL1": "soccer_germany_bundesliga",
    "CL": "soccer_uefa_champs_league",
}
ORANLAR = {}
ORAN_YEDEK = set()
ORAN_ZAMAN = ""


def oran_anahtari_oku():
    anahtar = os.environ.get("ODDS_KEY")
    if anahtar:
        return anahtar.strip()
    try:
        with open("anahtar_oran.txt", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def ad_sade(x):
    x = unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode().lower()
    x = x.replace("&", " and ")
    kelimeler = [w for w in re.split(r"[^a-z0-9]+", x) if w and w not in ("fc", "afc", "cf", "ac", "as", "ssc", "fsv", "sv", "vfl", "vfb", "sc", "1", "calcio")]
    return " ".join(kelimeler)


def ad_benzerlik(a, b):
    a, b = ad_sade(a), ad_sade(b)
    if not a or not b:
        return 0
    oran = difflib.SequenceMatcher(None, a, b).ratio()
    if set(a.split()) <= set(b.split()) or set(b.split()) <= set(a.split()):
        oran = max(oran, 0.9)
    return oran


def oran_olayi_bul(olaylar, mac):
    hedef = mac["zaman"]
    yakin = [o for o in olaylar if abs(datetime.fromisoformat(o["commence_time"].replace("Z", "+00:00")) - hedef) <= timedelta(hours=2)]
    if not yakin:
        return None
    if len(yakin) == 1:
        return yakin[0]
    en, en_puan = None, 0
    for o in yakin:
        puan = ad_benzerlik(mac["ev"]["name"], o["home_team"]) + ad_benzerlik(mac["dep"]["name"], o["away_team"])
        if puan > en_puan:
            en, en_puan = o, puan
    return en if en_puan >= 0.9 else None


def piyasa_ve_secim(tahmin):
    if tahmin.startswith("MS"):
        return "h2h", None
    if tahmin.startswith("KG"):
        return "btts", None
    return "alternate_totals", float(tahmin.split()[0].replace(",", "."))


def site_fiyati(site, tahmin, olay):
    piyasa, nokta = piyasa_ve_secim(tahmin)
    for m in site["markets"]:
        if m["key"] != piyasa:
            continue
        for o in m["outcomes"]:
            if piyasa == "h2h":
                ad_ = {"MS 1": olay["home_team"], "MS X": "Draw", "MS 2": olay["away_team"]}[tahmin]
                if o["name"] == ad_:
                    return o["price"]
            elif piyasa == "btts":
                if o["name"] == ("Yes" if tahmin == "KG Var" else "No"):
                    return o["price"]
            else:
                if o.get("point") == nokta and o["name"] == ("Over" if tahmin.endswith("Üst") else "Under"):
                    return o["price"]
    return None


def fiyat_bul(olay_oran, tahmin, olay):
    # Önce Pinnacle; yoksa diğer sitelerin ortası (medyan). Dönüş: (fiyat, yedek_mi)
    siteler = olay_oran.get("bookmakers", [])
    for b in siteler:
        if b["key"] == ORAN_SITE:
            f = site_fiyati(b, tahmin, olay)
            if f:
                return f, False
    fiyatlar = sorted(f for f in (site_fiyati(b, tahmin, olay) for b in siteler) if f)
    if fiyatlar:
        return fiyatlar[len(fiyatlar) // 2], True
    return None, False


PIYASA_DOSYA = "piyasa.json"
PIYASA_ARALIK_SAAT = 24  # tüm maçların 1/X/2 ve alt/üst oranları en fazla bu kadar saatte bir yenilenir (lig başına 2 kredi)
PIYASA_SURUM = 2
PIYASA = {}


def piyasa_olayi(olay):
    # Bir maçın 1/X/2 oranını sadeleştirir: önce Pinnacle, yoksa diğer sitelerin ortası
    siteler = olay.get("bookmakers", [])

    def h2h(site):
        for m in site["markets"]:
            if m["key"] == "h2h":
                f = {o["name"]: o["price"] for o in m["outcomes"]}
                t = (f.get(olay["home_team"]), f.get("Draw"), f.get(olay["away_team"]))
                if all(t):
                    return t
        return None

    pin = next((b for b in siteler if b["key"] == ORAN_SITE), None)
    fiyat = h2h(pin) if pin else None
    yedek = False
    if fiyat is None:
        hepsi = [x for x in (h2h(b) for b in siteler) if x]
        if not hepsi:
            return None
        fiyat = tuple(sorted(x[i] for x in hepsi)[len(hepsi) // 2] for i in range(3))
        yedek = True
    return {
        "home_team": olay["home_team"],
        "away_team": olay["away_team"],
        "commence_time": olay["commence_time"],
        "f": list(fiyat),
        "yedek": yedek,
        "t": toplam_sec(([pin] if pin else []) + siteler),
    }


def toplam_sec(siteler):
    # Maçın ana alt/üst çizgisi: [çizgi, üst oranı, alt oranı]. Sadece .0 ve .5 çizgiler alınır.
    for site in siteler:
        adaylar = []
        for m in site["markets"]:
            if m["key"] != "totals":
                continue
            noktalar = {}
            for x in m["outcomes"]:
                noktalar.setdefault(x.get("point"), {})[x["name"]] = x["price"]
            for nokta, f in noktalar.items():
                if nokta is not None and f.get("Over") and f.get("Under") and nokta * 2 == int(nokta * 2):
                    adaylar.append((abs(f["Over"] - f["Under"]), nokta, f["Over"], f["Under"]))
        if adaylar:
            return list(min(adaylar)[1:])
    return None


def piyasa_xg(p1, p2, hat, ust_orani, alt_orani):
    # 1/X/2 ve alt/üst oranlarına uyan beklenen golleri (ev, deplasman) bulur
    a, b = 1 / ust_orani, 1 / alt_orani
    r = a / (a + b)
    if not 0.02 < r < 0.98:
        return None

    def oran(T):
        ust = alt = 0
        for n in range(30):
            q = poisson(n, T)
            if n > hat:
                ust += q
            elif n < hat:
                alt += q
        return ust / (ust + alt)

    lo, hi = 0.2, 9.0
    for _ in range(40):
        T = (lo + hi) / 2
        if oran(T) < r:
            lo = T
        else:
            hi = T
    T = (lo + hi) / 2
    hedef = p1 - p2
    lo, hi = 0.02, 0.98
    for _ in range(40):
        pay = (lo + hi) / 2
        q1, _, q2, *_ = olasiliklar(T * pay, T * (1 - pay))
        if q1 - q2 < hedef:
            lo = pay
        else:
            hi = pay
    pay = (lo + hi) / 2
    return T * pay, T * (1 - pay)


def piyasayi_yukle():
    global PIYASA
    simdi = datetime.now(KARADAG)
    try:
        with open(PIYASA_DOSYA, encoding="utf-8") as f:
            onbellek = json.load(f)
    except (FileNotFoundError, ValueError):
        onbellek = {}
    PIYASA = onbellek.get("ligler", {})
    zaman = onbellek.get("zaman")
    if zaman and onbellek.get("surum") == PIYASA_SURUM and simdi - datetime.fromisoformat(zaman) < timedelta(hours=PIYASA_ARALIK_SAAT):
        print("Piyasa oranları yeni, yenilenmedi")
        return
    if os.environ.get("GITHUB_ACTIONS") and not onbellek:
        print("Güvenlik: piyasa.json yok, GitHub'da kredi harcamamak için çekilmedi")
        return
    anahtar = oran_anahtari_oku()
    if not anahtar:
        print("Oran anahtarı yok, piyasa oranları atlandı")
        return
    yeni = {}
    harcanan = 0
    for kod, spor in ODDS_LIG.items():
        try:
            r = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{spor}/odds",
                params={"apiKey": anahtar, "regions": "eu", "markets": "h2h,totals", "oddsFormat": "decimal"},
                timeout=30,
            )
            if r.status_code != 200:
                print("Piyasa isteği başarısız:", kod, r.status_code)
                continue
            harcanan += int(r.headers.get("x-requests-last", 1))
            yeni[kod] = [o for o in (piyasa_olayi(x) for x in r.json()) if o]
        except Exception as hata:
            print("Piyasa hatası:", kod, hata)
    if yeni:
        PIYASA = {**PIYASA, **yeni}
        with open(PIYASA_DOSYA, "w", encoding="utf-8") as f:
            json.dump({"zaman": simdi.isoformat(), "surum": PIYASA_SURUM, "ligler": PIYASA}, f, ensure_ascii=False)
    print(f"Piyasa oranları güncellendi, {harcanan} kredi")


def piyasa_olayini_bul(mac):
    kod = {v: k for k, v in LIGLER.items()}.get(mac["lig"])
    return oran_olayi_bul(PIYASA.get(kod, []), mac)


def ms_fiyati(mac, tahmin):
    olay = piyasa_olayini_bul(mac)
    if not olay:
        return None
    return olay["f"][{"MS 1": 0, "MS X": 1, "MS 2": 2}[tahmin]], olay["yedek"]


def piyasayi_uygula(tum):
    sayac = 0
    toplam_sayac = 0
    for m in tum:
        olay = piyasa_olayini_bul(m)
        if not olay:
            continue
        p = [1 / x for x in olay["f"]]
        t = sum(p)
        m["a"], m["b"], m["c"] = [round(100 * x / t) for x in p]
        sayac += 1
        if olay.get("t"):
            try:
                xg = piyasa_xg(p[0] / t, p[2] / t, olay["t"][0], olay["t"][1], olay["t"][2])
                if xg:
                    _, _, _, u15, u25, kg = olasiliklar(*xg)
                    m["ust15"], m["ust"], m["kg"] = round(u15 * 100), round(u25 * 100), round(kg * 100)
                    m["ev_xg"], m["dep_xg"] = xg
                    toplam_sayac += 1
            except Exception as hata:
                print("Alt/üst hesabı atlandı:", hata)
    print(f"{sayac} maçın 1/X/2 yüzdesi, {toplam_sayac} maçın alt/üst/KG yüzdesi bahis sitesi oranlarından alındı")


def oranlari_guncelle(gecmis, tum):
    global ORANLAR, ORAN_ZAMAN, ORAN_YEDEK
    simdi = datetime.now(KARADAG)
    try:
        with open(ORAN_DOSYA, encoding="utf-8") as f:
            onbellek = json.load(f)
    except (FileNotFoundError, ValueError):
        onbellek = {}
    ORANLAR = onbellek.get("oranlar", {})
    ORAN_YEDEK = set(onbellek.get("yedek", []))
    ms_haritasi = {m["id"]: m for m in tum}
    for k in gecmis["kuponlar"]:
        for b in k["bacaklar"]:
            if b["sonuc"] is not None or not b["tahmin"].startswith("MS") or b["id"] not in ms_haritasi:
                continue
            mac = ms_haritasi[b["id"]]
            if mac["zaman"] <= simdi:
                continue
            f = ms_fiyati(mac, b["tahmin"])
            if f:
                anahtar_ms = f"{b['id']}|{b['tahmin']}"
                ORANLAR[anahtar_ms] = f[0]
                if f[1]:
                    ORAN_YEDEK.add(anahtar_ms)
                else:
                    ORAN_YEDEK.discard(anahtar_ms)
    eski_zaman = onbellek.get("zaman")
    sadece_eksik = False
    if eski_zaman:
        ORAN_ZAMAN = datetime.fromisoformat(eski_zaman).strftime("%d.%m %H:%M")
        if simdi - datetime.fromisoformat(eski_zaman) < timedelta(hours=ORAN_ARALIK_SAAT):
            mac_ids = {m["id"] for m in tum if m["zaman"] > simdi}
            eksik = [
                b for k in gecmis["kuponlar"] for b in k["bacaklar"]
                if b["sonuc"] is None and b["id"] in mac_ids and f"{b['id']}|{b['tahmin']}" not in ORANLAR
            ]
            if not eksik:
                print("Oranlar yeni, yenilenmedi")
                return
            sadece_eksik = True
            print(f"{len(eksik)} bacağın oranı eksik, sadece onlar çekilecek")
    anahtar = oran_anahtari_oku()
    if not anahtar:
        print("Oran anahtarı yok, oranlar atlandı")
        return
    mac_haritasi = {m["id"]: m for m in tum}
    yeni = {}
    yeni_yedek = set()
    kod_bul = {v: k for k, v in LIGLER.items()}
    olay_onbellek = {}
    harcanan = 0
    for k in gecmis["kuponlar"]:
        for b in k["bacaklar"]:
            if b["sonuc"] is not None or b["id"] not in mac_haritasi:
                continue
            mac = mac_haritasi[b["id"]]
            if mac["zaman"] <= simdi:
                continue
            if sadece_eksik and f"{b['id']}|{b['tahmin']}" in ORANLAR:
                continue
            if b["tahmin"].startswith("MS") and ms_fiyati(mac, b["tahmin"]):
                continue
            anahtar_lig = ODDS_LIG.get(kod_bul.get(mac["lig"]))
            if not anahtar_lig:
                continue
            try:
                if anahtar_lig not in olay_onbellek:
                    r = requests.get(f"https://api.the-odds-api.com/v4/sports/{anahtar_lig}/events", params={"apiKey": anahtar}, timeout=30)
                    olay_onbellek[anahtar_lig] = r.json() if r.status_code == 200 else []
                olay = oran_olayi_bul(olay_onbellek[anahtar_lig], mac)
                if not olay:
                    print("Oran için maç eşleşmedi:", ad(mac["ev"]), "-", ad(mac["dep"]))
                    continue
                piyasa, _ = piyasa_ve_secim(b["tahmin"])
                r = requests.get(
                    f"https://api.the-odds-api.com/v4/sports/{anahtar_lig}/events/{olay['id']}/odds",
                    params={"apiKey": anahtar, "regions": "eu", "markets": piyasa, "oddsFormat": "decimal"},
                    timeout=30,
                )
                harcanan += 1
                if r.status_code != 200:
                    print("Oran isteği başarısız:", r.status_code)
                    continue
                fiyat, yedek = fiyat_bul(r.json(), b["tahmin"], olay)
                if fiyat:
                    anahtar_k = f"{b['id']}|{b['tahmin']}"
                    yeni[anahtar_k] = fiyat
                    if yedek:
                        yeni_yedek.add(anahtar_k)
                else:
                    print("Oran bulunamadı:", ad(mac["ev"]), b["tahmin"])
            except Exception as hata:
                print("Oran hatası:", hata)
    if yeni:
        ORANLAR = {**ORANLAR, **yeni}
        ORAN_YEDEK = (ORAN_YEDEK - set(yeni)) | yeni_yedek
        if not sadece_eksik:
            ORAN_ZAMAN = simdi.strftime("%d.%m %H:%M")
        kayit_zaman = eski_zaman if sadece_eksik else simdi.isoformat()
        with open(ORAN_DOSYA, "w", encoding="utf-8") as f:
            json.dump({"zaman": kayit_zaman, "oranlar": ORANLAR, "yedek": sorted(ORAN_YEDEK)}, f, ensure_ascii=False, indent=1)
    print(f"Oranlar güncellendi, {len(yeni)} oran, {harcanan} kredi")


DURUM_YAZI = {"bekliyor": "Bekliyor", "tuttu": "Tuttu", "tutmadi": "Tutmadı", "iptal": "İptal"}


def bacak_ikon(sonuc):
    if sonuc is True:
        return "✅"
    if sonuc is False:
        return "❌"
    if sonuc == "iptal":
        return "➖"
    return "⏳"


def oran_etiketi(b):
    if b["sonuc"] is not None:
        return ""
    fiyat = ORANLAR.get(f"{b['id']}|{b['tahmin']}")
    if not fiyat:
        return ""
    yildiz = "*" if f"{b['id']}|{b['tahmin']}" in ORAN_YEDEK else ""
    return f"<span class='oran'>{fiyat:.2f}{yildiz}</span>"


KISA_GUNLER = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]


def toplam_oran_yazisi(k):
    if any(b["sonuc"] is not None for b in k["bacaklar"]):
        return ""
    fiyatlar = [ORANLAR.get(f"{b['id']}|{b['tahmin']}") for b in k["bacaklar"]]
    if not all(fiyatlar):
        return ""
    t = 1
    for f in fiyatlar:
        t *= f
    return f"<span class='oran-toplam'>Toplam oran <b>{t:.2f}</b></span>"


def kupon_html(k):
    durum = kupon_durumu(k)
    html = f"<div class='kupon {durum}'><div class='kupon-baslik'>{'ŞL ' if k.get('grup') == 'CL' else ''}Kupon {k['no']}<span class='rozet {durum}'>{DURUM_YAZI[durum]}</span></div>"
    for b in k["bacaklar"]:
        z = datetime.fromisoformat(b["zaman"]).astimezone(KARADAG)
        zaman = z.strftime("%d.%m") + " " + KISA_GUNLER[z.weekday()] + " · " + z.strftime("%H:%M")
        skor = f" · {b['skor']}" if b.get("skor") else ""
        oran_html = oran_etiketi(b) or "<span class='oran bos'></span>"
        html += (
            f"<div class='bacak'><div class='bilgi'><b>{b['ev']} - {b['dep']}</b><small>{zaman}{skor}</small></div>"
            f"<div class='secim-kutu'><span class='tahmin'>{b['tahmin']}</span>"
            f"{oran_html}"
            f"<span class='kutu {kutu_rengi(b['yuzde'])}'>%{b['yuzde']}</span>"
            f"<span class='ikon'>{bacak_ikon(b['sonuc'])}</span></div></div>"
        )
    html += f"<div class='kupon-toplam'>Tutma ihtimali <b>%{k['toplam']:.0f}</b>{toplam_oran_yazisi(k)}</div></div>"
    return html


def tur(tahmin):
    if tahmin.startswith("MS"):
        return "Maç sonucu"
    if tahmin.startswith("KG"):
        return "Karşılıklı gol"
    return "Alt / Üst"


def performans_html(kuponlar):
    durumlar = [kupon_durumu(k) for k in kuponlar]
    tuttu = durumlar.count("tuttu")
    tutmadi = durumlar.count("tutmadi")
    bekliyor = durumlar.count("bekliyor")
    karar = tuttu + tutmadi
    oran = f"%{tuttu / karar * 100:.0f}" if karar else "-"
    html = "<div class='performans'><h2>Performans</h2><div class='stat-izgara'>"
    for sayi, etiket in [(len(kuponlar), "Toplam kupon"), (tuttu, "Tuttu"), (tutmadi, "Tutmadı"), (bekliyor, "Bekliyor"), (oran, "Tutma oranı")]:
        html += f"<div class='stat'><b>{sayi}</b><span>{etiket}</span></div>"
    html += "</div>"
    if karar:
        beklenen = sum(k["toplam"] for k, d in zip(kuponlar, durumlar) if d in ("tuttu", "tutmadi")) / karar
        html += f"<p class='kupon-not'>Modelin kuponlar için ortalama beklentisi %{beklenen:.0f}, gerçekleşen {oran}.</p>"
    istat = {}
    for k in kuponlar:
        for b in k["bacaklar"]:
            if b["sonuc"] is True or b["sonuc"] is False:
                v = istat.setdefault(tur(b["tahmin"]), [0, 0, 0])
                v[0] += 1 if b["sonuc"] else 0
                v[1] += 1
                v[2] += b["yuzde"]
    if istat:
        html += "<table class='tablo'><tr><th>Tahmin türü</th><th>İsabet</th><th>Gerçekleşen</th><th>Model beklentisi</th></tr>"
        for ad_, (h, t, sp) in istat.items():
            html += f"<tr><td>{ad_}</td><td>{h}/{t}</td><td>%{h / t * 100:.0f}</td><td>%{sp / t:.0f}</td></tr>"
        html += "</table>"
    else:
        html += "<p class='kupon-not'>Henüz sonuçlanan maç yok. Sonuçlar geldikçe burası otomatik dolacak.</p>"
    return html + "</div>"


def kuponlari_yaz(gecmis):
    kuponlar = gecmis["kuponlar"]
    if not kuponlar:
        return ""
    def guncel_bul(grup):
        g = [k for k in kuponlar if k.get("grup", "Genel") == grup]
        if not g:
            return []
        son = max(k["parti"] for k in g)
        return sorted([k for k in g if k["parti"] == son], key=lambda k: k["no"])

    guncel = guncel_bul("Genel")
    guncel_cl = guncel_bul("CL")
    kullanilan = {id(k) for k in guncel + guncel_cl}
    eski = sorted([k for k in kuponlar if id(k) not in kullanilan], key=lambda k: (-k["parti"], k["no"]))[:30]
    ilk = (guncel or guncel_cl)[0]
    hazir = datetime.fromisoformat(ilk["olusturma"]).strftime("%d.%m %H:%M")
    html = f"<div class='kuponlar'><h2>Önerilen Kuponlar <small>hazırlanma: {hazir}</small></h2>"
    html += "<div class='kupon-izgara'>" + "".join(kupon_html(k) for k in guncel) + "</div>"
    if guncel_cl:
        html += "<h3 class='alt-baslik'>Şampiyonlar Ligi Kuponları</h3>"
        html += "<div class='kupon-izgara'>" + "".join(kupon_html(k) for k in guncel_cl) + "</div>"
    html += "<p class='kupon-not'>Yaklaşan maçlardan seçilir, her kuponun maçları aynı gün oynanır. Kupon 1 en yüksek ihtimallidir. Maçlar bitene kadar aynı kuponlar kalır, sonuçlar otomatik işlenir. Yüzdeler bahis sitesi oranlarından hesaplanır, oranı bulunamayan maçlarda model kullanılır. Kazanç garantisi yoktur.</p>"
    if ORANLAR:
        html += f"<p class='kupon-not'>Oranlar Pinnacle sitesinden alınır, SBbet oranlarından farklı olabilir ve maç başlayana kadar değişir. Son güncelleme: {ORAN_ZAMAN}.</p>"
        if ORAN_YEDEK:
            html += "<p class='kupon-not'>* işaretli oranlar Pinnacle'da bulunamadığı için diğer sitelerin ortası alınmıştır.</p>"
    html += "</div>"
    html += performans_html(kuponlar)
    if eski:
        html += "<div class='kuponlar'><details><summary>Geçmiş kuponlar</summary><div class='kupon-izgara'>"
        html += "".join(kupon_html(k) for k in eski) + "</div></details></div>"
    return html


PUANLAR = {}


def espn_puan_durumu(kod):
    lig = ESPN_LIGLER[kod]
    adres = f"{ESPN_ADRES}/v2/sports/soccer/{lig}/standings"
    try:
        veri = requests.get(adres, timeout=30).json()
    except Exception as hata:
        print("ESPN puan durumu alınamadı:", kod, hata)
        return []
    tablolar = []
    for cocuk in veri.get("children", []):
        satirlar = []
        for i, g in enumerate(cocuk.get("standings", {}).get("entries", []), 1):
            st = {x.get("name"): x.get("value") for x in g.get("stats", [])}
            t = g["team"]
            logolar = t.get("logos") or []
            av = st.get("pointDifferential")
            if av is None:
                av = (st.get("pointsFor") or 0) - (st.get("pointsAgainst") or 0)
            satirlar.append({
                "position": int(st.get("rank") or i),
                "team": {
                    "name": t.get("displayName", ""),
                    "shortName": t.get("shortDisplayName") or t.get("displayName", ""),
                    "crest": logolar[0]["href"] if logolar else "",
                },
                "playedGames": int(st.get("gamesPlayed") or 0),
                "won": int(st.get("wins") or 0),
                "draw": int(st.get("ties") or 0),
                "lost": int(st.get("losses") or 0),
                "goalDifference": int(av),
                "points": int(st.get("points") or 0),
            })
        satirlar.sort(key=lambda r: r["position"])
        if satirlar:
            tablolar.append({"type": "TOTAL", "table": satirlar})
    if not tablolar:
        print("ESPN puan durumu boş geldi:", kod)
    return tablolar


def puan_durumu(kod):
    if kod in ESPN_LIGLER:
        return espn_puan_durumu(kod)
    adres = f"https://api.football-data.org/v4/competitions/{kod}/standings"
    for deneme in range(2):
        try:
            veri = requests.get(adres, headers={"X-Auth-Token": ANAHTAR}, timeout=30).json()
        except Exception as hata:
            print("Puan durumu alınamadı:", kod, hata)
            veri = {}
        tablolar = [t for t in veri.get("standings", []) if t.get("type") == "TOTAL"]
        if tablolar:
            return tablolar
        if deneme == 0:
            time.sleep(20)  # istek sınırına takıldıysak bir kez daha dene
    print("Puan durumu boş geldi:", kod)
    return []


def puan_html(puanlar):
    html = ""
    for kod, ad_lig in LIGLER.items():
        tablolar = puanlar.get(kod)
        if not tablolar:
            continue
        html += f"<div class='puan-lig' data-lig='{ad_lig}' style='display:none'>"
        html += f"<div class='puan-baslik'><b>{ad_lig}</b><button class='puan-kapat' onclick='puanKapat()'>✕</button></div>"
        for t in tablolar:
            if len(tablolar) > 1 and t.get("group"):
                html += f"<div class='puan-grup'>{t['group'].replace('_', ' ')}</div>"
            html += "<table class='tablo puan-tablo'>"
            html += "<colgroup><col style='width:26px'><col><col style='width:26px'><col style='width:26px'><col style='width:26px'><col style='width:26px'><col style='width:36px'><col style='width:30px'></colgroup>"
            html += "<tr><th>#</th><th>Takım</th><th>O</th><th>G</th><th>B</th><th>M</th><th>Av</th><th>P</th></tr>"
            for r in t["table"]:
                takim = r["team"]
                isim = takim.get("shortName") or takim.get("name", "")
                logo = f"<img src='{takim['crest']}' alt=''>" if takim.get("crest") else ""
                av = r["goalDifference"]
                av = f"+{av}" if av > 0 else str(av)
                html += (
                    f"<tr><td>{r['position']}</td><td class='pt-takim'>{logo}{isim}</td>"
                    f"<td>{r['playedGames']}</td><td>{r['won']}</td><td>{r['draw']}</td><td>{r['lost']}</td>"
                    f"<td>{av}</td><td><b>{r['points']}</b></td></tr>"
                )
            html += "</table>"
        html += "</div>"
    return html


tum = []
for kod in LIGLER:
    tum += lig_maclari(kod)
    print(LIGLER[kod], "tamam")
for kod in LIGLER:
    if kod not in ESPN_LIGLER:
        time.sleep(7)  # ücretsiz anahtar dakikada 10 isteğe izin verir
    PUANLAR[kod] = puan_durumu(kod)
    print(LIGLER[kod], "puan durumu tamam")
puan_icerik = puan_html(PUANLAR)
puan_secenekler = "".join(f"<option>{ad}</option>" for kod, ad in LIGLER.items() if PUANLAR.get(kod))
tum.sort(key=lambda s: s["zaman"])
piyasayi_yukle()
piyasayi_uygula(tum)

kartlar = "".join(kart_yap(s) for s in tum)
gecmis = gecmis_oku()
sonuclari_isle(gecmis)
sinir = datetime.now(KARADAG) + timedelta(days=GUN_PENCERE)
lig_havuz = [m for m in tum if m["lig"] != LIGLER["CL"] and m["zaman"] <= sinir]
cl_havuz = [m for m in tum if m["lig"] == LIGLER["CL"]]
yeni_parti_gerekirse(gecmis, lig_havuz, "Genel", KUPON_ADEDI)
yeni_parti_gerekirse(gecmis, cl_havuz, "CL", CL_KUPON_ADEDI)
gecmis_yaz(gecmis)
oranlari_guncelle(gecmis, tum)
kuponlar_html = kuponlari_yaz(gecmis)
secenekler = "".join(f"<option>{ad}</option>" for ad in LIGLER.values())

SABLON = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WinTips</title>
<link rel="icon" href="logo.png">
<style>
body { margin: 0; font-family: 'Segoe UI', Arial, sans-serif; background: #0f172a; color: #e5e7eb; }
header { padding: 40px 20px 30px; text-align: center; color: white; background: linear-gradient(135deg, #1b2a4a, #2b4a7a); }
header .marka { display: flex; align-items: center; justify-content: center; gap: 14px; margin-bottom: 10px; }
header .marka img { height: 76px; width: 76px; object-fit: contain; filter: drop-shadow(0 2px 8px rgba(0,0,0,0.4)); }
header h1 { margin: 0; font-size: 42px; letter-spacing: 1px; }
header h1 span { color: #f5c542; }
header p { margin: 4px 0; color: #c9d6e8; }
.filtre { max-width: 1100px; margin: 24px auto 0; padding: 0 20px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.kupon-buton { font-size: 16px; padding: 8px 14px; background: #2b4a7a; color: white; border: none; border-radius: 8px; cursor: pointer; }
.kupon-buton:hover { background: #3b5f94; }
.kupon-buton.acik { background: #f5c542; color: #1f2937; }
#kupon-alani { display: none; }
.duzen { display: flex; justify-content: center; align-items: flex-start; gap: 20px; max-width: 1500px; margin: 0 auto; padding-right: 20px; box-sizing: border-box; }
.sol { flex: 0 1 1100px; min-width: 0; }
.sag { display: none; flex: 0 0 360px; width: 360px; position: sticky; top: 16px; margin-top: 24px; max-height: calc(100vh - 32px); overflow-y: auto; background: #1e293b; border-radius: 18px; padding: 14px; box-sizing: border-box; box-shadow: 0 2px 10px rgba(0,0,0,0.4); }
.sag.acik { display: block; }
.puan-baslik { display: flex; justify-content: space-between; align-items: center; font-size: 18px; }
.puan-kapat { background: none; border: none; color: #94a3b8; font-size: 18px; cursor: pointer; }
.puan-kapat:hover { color: white; }
.puan-grup { margin-top: 10px; color: #f5c542; font-size: 13px; font-weight: 600; }
.tablo.puan-tablo { margin-top: 8px; table-layout: fixed; background: #273449; }
.tablo.puan-tablo th, .tablo.puan-tablo td { padding: 6px 3px; font-size: 12px; }
.tablo.puan-tablo td.pt-takim { text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.puan-tablo img { width: 16px; height: 16px; object-fit: contain; vertical-align: middle; margin-right: 6px; }
@media (max-width: 1000px) { .duzen { flex-direction: column; align-items: stretch; padding-right: 0; } .sag { order: -1; flex: none; width: auto; position: static; margin: 16px 20px 0; max-height: 70vh; } }
select { font-size: 16px; padding: 8px 12px; background: #1e293b; color: #e5e7eb; border: 1px solid #334155; border-radius: 8px; }
.izgara { max-width: 1100px; margin: 20px auto 30px; padding: 0 20px; display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 18px; }
.kart { background: #1e293b; border-radius: 18px; padding: 18px; box-shadow: 0 2px 10px rgba(0,0,0,0.4); }
.ust { display: flex; justify-content: space-between; align-items: center; font-size: 15px; font-weight: 600; margin-bottom: 14px; }
.lig img { width: 24px; height: 16px; object-fit: cover; border-radius: 2px; vertical-align: middle; margin-right: 8px; }
.yildiz { cursor: pointer; font-size: 20px; color: #9ca3af; }
.yildiz:hover { color: #f5c542; }
.orta { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 14px; }
.takim { flex: 1; text-align: center; font-weight: bold; font-size: 17px; }
.takim img { width: 56px; height: 56px; object-fit: contain; display: block; margin: 0 auto 8px; }
.saat { text-align: center; white-space: nowrap; }
.saat .gun { display: block; font-size: 14px; color: #94a3b8; margin-bottom: 2px; }
.saat b { font-size: 22px; }
.saat small { display: block; font-size: 15px; color: #94a3b8; margin-top: 6px; }
.sonuc, .marketler { display: flex; gap: 10px; }
.sonuc { margin-bottom: 4px; }
.marketler { margin-top: 14px; gap: 12px; }
.sutun { flex: 1; }
.etiket { text-align: center; color: #94a3b8; font-weight: 600; font-size: 14px; margin-bottom: 4px; }
.panel { background: #273449; border-radius: 12px; padding: 8px 6px 6px; }
.panel .etiket { font-size: 12px; color: #94a3b8; margin-bottom: 6px; }
.kutu { text-align: center; color: white; font-weight: bold; border-radius: 10px; padding: 6px 0; font-size: 15px; }
.kutu.buyuk { padding: 10px 0; font-size: 18px; }
.cift { display: flex; gap: 4px; }
.cift .kutu { flex: 1; }
.yesil { background: #22b14c; }
.sari { background: #ffc90e; color: #1f2937; }
.kirmizi { background: #ed1c24; }
.kuponlar { max-width: 1100px; margin: 24px auto 0; padding: 0 20px; }
.kuponlar h2 { margin: 0 0 12px; font-size: 22px; }
.kupon-izgara { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 18px; }
.kupon { background: #1e293b; border-radius: 18px; padding: 18px; box-shadow: 0 2px 10px rgba(0,0,0,0.4); border-top: 5px solid #f5c542; }
.kupon-baslik { font-weight: bold; font-size: 17px; margin-bottom: 8px; }
.bacak { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px solid #334155; min-height: 74px; box-sizing: border-box; }
.bilgi b { display: block; font-size: 15px; }
.bilgi small { display: block; color: #94a3b8; font-size: 12px; white-space: nowrap; }
.secim-kutu { display: grid; grid-template-columns: 62px 54px 42px 20px; align-items: center; gap: 8px; white-space: nowrap; }
.tahmin { font-weight: bold; font-size: 14px; text-align: right; }
.secim-kutu .oran { text-align: center; padding: 5px 0; }
.oran.bos { background: none; }
.secim-kutu .ikon { text-align: center; }
@media (max-width: 480px) { .secim-kutu { grid-template-columns: 54px 48px 38px 18px; gap: 5px; } }
.kupon-toplam { margin-top: 14px; padding: 10px; border-radius: 12px; text-align: center; color: white; background: linear-gradient(135deg, #1b2a4a, #2b4a7a); }
.kupon-toplam b { color: #f5c542; font-size: 20px; margin-left: 6px; }
.oran { background: #273449; color: #f5c542; font-weight: bold; font-size: 14px; padding: 5px 8px; border-radius: 8px; }
.oran-toplam { display: block; margin-top: 6px; font-size: 14px; }
.oran-toplam b { font-size: 20px; }
.kupon-not { color: #94a3b8; font-size: 12px; margin: 10px 0 0; }
.alt-baslik { margin: 26px 0 12px; font-size: 18px; color: #f5c542; }
.kuponlar h2 small { font-size: 12px; font-weight: normal; color: #94a3b8; margin-left: 8px; }
.kupon.tuttu { border-top-color: #22b14c; }
.kupon.tutmadi { border-top-color: #ed1c24; }
.rozet { float: right; font-size: 12px; padding: 3px 10px; border-radius: 10px; color: white; background: #9ca3af; }
.rozet.tuttu { background: #22b14c; }
.rozet.tutmadi { background: #ed1c24; }
.ikon { font-size: 16px; }
.performans { max-width: 1100px; margin: 24px auto 0; padding: 0 20px; }
.performans h2 { margin: 0 0 12px; font-size: 22px; }
.stat-izgara { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; }
.stat { background: #1e293b; border-radius: 14px; padding: 14px; text-align: center; box-shadow: 0 2px 10px rgba(0,0,0,0.4); }
.stat b { display: block; font-size: 26px; }
.stat span { color: #94a3b8; font-size: 13px; }
.tablo { width: 100%; margin-top: 14px; background: #1e293b; border-radius: 14px; border-collapse: collapse; overflow: hidden; box-shadow: 0 2px 10px rgba(0,0,0,0.4); }
.tablo th, .tablo td { padding: 10px 12px; text-align: center; border-bottom: 1px solid #334155; font-size: 14px; }
.tablo th { background: #273449; color: #94a3b8; font-weight: 600; }
details summary { cursor: pointer; font-weight: bold; margin: 18px 0 12px; }
</style>
</head>
<body>
<header>
<div class="marka"><img src="logo.png" alt="WinTips"><h1>Win<span>Tips</span></h1></div>
<p>Son güncelleme: ZAMAN</p>
</header>
<div class="duzen">
<div class="sol">
<div class="filtre">
<select id="lig" onchange="filtrele()">
<option>Tüm ligler</option>
SECENEKLER
</select>
KUPONBUTON
PUANSECIM
</div>
<div id="kupon-alani">
KUPONLAR
</div>
<div class="izgara">
KARTLAR
</div>
</div>
<aside class="sag" id="puan-alani">
PUANLAR
</aside>
</div>
<script>
function yildiz(el) {
  el.textContent = el.textContent === '☆' ? '★' : '☆';
}
function kuponGoster() {
  var alan = document.getElementById("kupon-alani");
  var dugme = document.getElementById("kupon-dugme");
  var acik = alan.style.display === "block";
  alan.style.display = acik ? "none" : "block";
  dugme.classList.toggle("acik", !acik);
}
function puanSec() {
  var secim = document.getElementById("puan-sec").value;
  var tablolar = document.querySelectorAll(".puan-lig");
  for (var j = 0; j < tablolar.length; j++) {
    tablolar[j].style.display = tablolar[j].dataset.lig === secim ? "" : "none";
  }
  document.getElementById("puan-alani").classList.toggle("acik", secim !== "");
}
function puanKapat() {
  document.getElementById("puan-sec").value = "";
  puanSec();
}
function filtrele() {
  var secim = document.getElementById("lig").value;
  var kartlar = document.querySelectorAll(".kart");
  for (var i = 0; i < kartlar.length; i++) {
    var basladi = Date.now() >= Number(kartlar[i].dataset.bas);
    var goster = !basladi && (secim === "Tüm ligler" || kartlar[i].dataset.lig === secim);
    kartlar[i].style.display = goster ? "" : "none";
  }
}
filtrele();
setInterval(filtrele, 60000);
</script>
</body>
</html>"""

zaman = datetime.now(KARADAG).strftime("%d.%m.%Y %H:%M")
kupon_buton = "<button id='kupon-dugme' class='kupon-buton' onclick='kuponGoster()'>Önerilen Kuponlar</button>" if kuponlar_html else ""
puan_sec = f"<select id='puan-sec' onchange='puanSec()'><option value=''>Puan Durumu</option>{puan_secenekler}</select>" if puan_icerik else ""
sayfa = SABLON.replace("KUPONBUTON", kupon_buton).replace("PUANSECIM", puan_sec).replace("ZAMAN", zaman).replace("SECENEKLER", secenekler).replace("KUPONLAR", kuponlar_html).replace("PUANLAR", puan_icerik).replace("KARTLAR", kartlar)

with open("tahmin.html", "w", encoding="utf-8") as f:
    f.write(sayfa)
print("tahmin.html hazır")