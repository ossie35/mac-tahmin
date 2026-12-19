import difflib
from html import escape as kacis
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
FORMLAR = {}
PERF = ""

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

# Canlı kupon takibi: tarayıcı, bu liglerin ESPN skor tablosundan canlı skoru çeker
CANLI_SLUG = {"PL": "eng.1", "PD": "esp.1", "SA": "ita.1", "BL1": "ger.1", "FL1": "fra.1", "CL": "uefa.champions", "EL": "uefa.europa", "TR1": "tur.1"}
CANLI_LIG = {LIGLER[k]: v for k, v in CANLI_SLUG.items() if k in LIGLER}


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

    form = {}
    for m in sorted(biten, key=lambda x: x["utcDate"]):
        eg = m["score"]["fullTime"]["home"]
        dg = m["score"]["fullTime"]["away"]
        for takim_, a_, b_ in [(m["homeTeam"]["name"], eg, dg), (m["awayTeam"]["name"], dg, eg)]:
            form.setdefault(takim_, []).append("G" if a_ > b_ else ("B" if a_ == b_ else "M"))

    FORMLAR[kod] = {t: "".join(v[-5:]) for t, v in form.items()}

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
            "form_ev": "".join(form.get(ev, [])[-5:]),
            "form_dep": "".join(form.get(dep, [])[-5:]),
            "ev_xg": ev_xg,
            "dep_xg": dep_xg,
            # Saf model olasılıkları (piyasa oranları sonradan a/b/c'nin üstüne yazılır; değer hesabı bunları kullanır)
            "m_p": (p1, px, p2, ust),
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


HALKA_SINIF = {"yesil": "hg", "sari": "hs", "kirmizi": "hk"}


def form_kutulari(dizi):
    return "".join(f"<i class='fk f{h}'>{h}</i>" for h in dizi)


def halka_html(etiket, y, renk, alt=""):
    ust = f"<span class='hk-ust'>{etiket}</span>"
    alt_html = f"<span class='hk-alt'>{alt}</span>" if alt else ""
    return f"<div class='hk-kol'>{ust}<div class='halka {HALKA_SINIF[renk]}' style='--p:{y}'><b>%{y}</b></div>{alt_html}</div>"


# Eksik oyuncular: Fantasy Premier League'in açık API'si (anahtar gerekmez). Sadece Premier Lig.
FPL_ADRES = "https://fantasy.premierleague.com/api/bootstrap-static/"
FPL_DURUM = {"i": "sakat", "s": "cezalı", "d": "şüpheli"}
FPL_EN_AZ_DAKIKA = 450  # sezonda en az 5 maçlık süre almış oyuncular "önemli" sayılır
EKSIK_ADLAR = {"spurs": "tottenham hotspur", "wolves": "wolverhampton wanderers", "nott'm forest": "nottingham forest"}
EKSIKLER = {}
EKSIK_YUKLENDI = False


def ad_belirteci(s):
    s = (s or "").lower().strip()
    s = EKSIK_ADLAR.get(s, s).replace(" utd", " united")
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    atlanan = {"fc", "cf", "afc", "ac", "as", "ssc", "sc", "fk", "sk", "the", "club", "de", "calcio", "1"}
    return [t for t in re.sub(r"[^a-z0-9 ]", " ", s).split() if t not in atlanan]


def ad_esles(a, b):
    # Kısa adın tüm kelimeleri uzun adda varsa eşleşir ("Man City" ~ "Manchester City")
    x, y = ad_belirteci(a), ad_belirteci(b)
    if not x or not y:
        return False
    kisa, uzun = (x, y) if len(x) <= len(y) else (y, x)
    return all(any(v == t or (len(t) >= 3 and v.startswith(t)) or (len(v) >= 3 and t.startswith(v)) for v in uzun) for t in kisa)


def eksikleri_yukle():
    global EKSIKLER, EKSIK_YUKLENDI
    try:
        r = requests.get(FPL_ADRES, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            print("Eksik oyuncu verisi alınamadı:", r.status_code)
            return
        veri = r.json()
    except Exception as hata:
        print("Eksik oyuncu verisi alınamadı:", hata)
        return
    takimlar = {t["id"]: t["name"] for t in veri.get("teams", [])}
    sonuc = {}
    for o in veri.get("elements", []):
        if o.get("status") not in FPL_DURUM or (o.get("minutes") or 0) < FPL_EN_AZ_DAKIKA:
            continue
        sonuc.setdefault(takimlar.get(o["team"], "?"), []).append({
            "ad": o.get("web_name", "?"),
            "durum": o["status"],
            "sans": o.get("chance_of_playing_next_round"),
            "haber": o.get("news", ""),
            "dk": o.get("minutes") or 0,
        })
    for liste in sonuc.values():
        liste.sort(key=lambda x: -x["dk"])
        del liste[6:]
    EKSIKLER = sonuc
    EKSIK_YUKLENDI = True
    print(f"Eksik oyuncular alındı: {sum(len(v) for v in sonuc.values())} oyuncu, {len(sonuc)} takım")


def takim_eksikleri(takim, lig):
    # None: bu lig için veri yok. Liste: eksik oyuncular (boş olabilir).
    if not EKSIK_YUKLENDI or lig != LIGLER.get("PL"):
        return None
    adaylar = [takim.get("name"), takim.get("shortName")]
    for fpl_ad, liste in EKSIKLER.items():
        if any(a and ad_esles(a, fpl_ad) for a in adaylar):
            return liste
    return []


def oyuncu_yazisi(o):
    yazi = FPL_DURUM[o["durum"]]
    if o["durum"] == "d" and o.get("sans") is not None:
        yazi += f" %{o['sans']}"
    return yazi


def eksik_html(takim, s):
    liste = takim_eksikleri(takim, s["lig"])
    if liste is None:
        return ""
    if not liste:
        return "<div class='eksik-kutu'><span class='stat-key'>EKSİKLER:</span> <span class='eksik-yok'>Önemli eksik yok ✅</span></div>"
    ogeler = "".join(
        f"<li title='{kacis(o['haber'], quote=True)}'>{kacis(o['ad'])} <small class='e-{o['durum']}'>{oyuncu_yazisi(o)}</small></li>"
        for o in liste
    )
    return f"<div class='eksik-kutu'><span class='stat-key'>EKSİKLER:</span><ul>{ogeler}</ul></div>"


def eksik_rozeti(s):
    ev = takim_eksikleri(s["ev"], s["lig"])
    dep = takim_eksikleri(s["dep"], s["lig"])
    if not ev and not dep:
        return ""
    def adlar(liste):
        return ", ".join(o["ad"] for o in (liste or [])) or "-"
    ipucu = kacis(f"Ev sahibi: {adlar(ev)} | Deplasman: {adlar(dep)}", quote=True)
    return f"<div class='eksik-rozet' title='{ipucu}'>🩹 Eksik: <b>{len(ev or [])}</b> - <b>{len(dep or [])}</b></div>"


def deger_rozeti(s):
    d = s.get("deger")
    if not d:
        return ""
    return (
        f"<div class='deger-rozet' title='Modelimizin olasılığı, bahis sitesinin oranından yüksek'>"
        f"<b>💎 DEĞERLİ</b> {kacis(d['etiket'])} @ {d['oran']:.2f} <small>(+%{d['fark']})</small></div>"
    )


def kart_yap(s):
    saat = s["zaman"].strftime("%H:%M")
    gun = gun_etiketi(s["zaman"])
    bayrak = f"https://flagcdn.com/w40/{s['bayrak']}.png"
    en = en_iyi(s)
    gol25 = max([("2,5 Üst", s["ust"]), ("2,5 Alt", 100 - s["ust"])], key=lambda x: x[1])
    secimler = [en["ms"], gol25, en["kg"]]
    en_iyi_secim = max(secimler, key=lambda x: x[1])
    ad_ev = kacis(ad(s["ev"]))
    ad_dep = kacis(ad(s["dep"]))
    ara = kacis((s["ev"]["name"] + " " + ad(s["ev"]) + " " + s["dep"]["name"] + " " + ad(s["dep"])).lower(), quote=True)

    renk3 = renkler([s["a"], s["b"], s["c"]])
    halkalar = (
        halka_html("1", s["a"], renk3[0], ad_ev)
        + halka_html("X", s["b"], renk3[1], "Beraberlik")
        + halka_html("2", s["c"], renk3[2], ad_dep)
    )

    def kutu(baslik, secim):
        etiket, y = secim
        vurgu = " en" if secim == en_iyi_secim else ""
        return f"<div class='kb{vurgu}'><span class='kb-et'>{baslik}</span><b>{etiket}</b><small>(%{y})</small></div>"

    guven = en_iyi_secim[1]
    satir = f"<div class='satir' data-id='{s['id']}' tabindex='0' role='button' data-lig='{s['lig']}' data-bas='{int(s['zaman'].timestamp() * 1000)}' data-gun='{s['zaman'].date().isoformat()}' data-ara='{ara}' data-guven='{guven}' data-en='{kacis(en_iyi_secim[0], quote=True)}' data-deger='{1 if s.get('deger') else 0}'>"
    satir += (
        f"<div class='tarih'><b>{saat}</b><small>{gun}</small>"
        f"<span class='lig-hap'><img src='{bayrak}' alt=''>{kacis(s['lig'])}</span></div>"
    )
    satir += (
        f"<div class='mac'><div class='tk-satir'><span class='ev'>{ad_ev}</span><img src='{s['ev'].get('crest', '')}' alt=''>"
        f"<span class='vs'>vs</span><img src='{s['dep'].get('crest', '')}' alt=''><span class='dep'>{ad_dep}</span></div>"
        f"<div class='form-satir'><div class='form'>{form_kutulari(s.get('form_ev', ''))}</div>"
        f"<div class='form'>{form_kutulari(s.get('form_dep', ''))}</div></div>{deger_rozeti(s)}{eksik_rozeti(s)}</div>"
    )
    satir += f"<div class='halkalar'>{halkalar}</div>"
    satir += (
        "<div class='kutular'>" + kutu("TIP", en["ms"]) + kutu("GOL", gol25) + kutu("KG", en["kg"])
        + f"<div class='kb ozet'><span class='kb-et'>En İyi</span><b>{kacis(en_iyi_secim[0])}</b></div></div>"
    )
    satir += halka_html("Güven", guven, "yesil" if guven >= 55 else ("sari" if guven >= 45 else "kirmizi")).replace("hk-kol", "hk-kol guven")
    return satir + "</div>\n"


def form_yazisi(dizi):
    # G yeşil, M kırmızı, B sarı (amber)
    if not dizi:
        return "-"
    return "-".join(f"<span class='f-{h}'>{h}</span>" for h in dizi)


def olasi_skor(ev_xg, dep_xg):
    en, en_p = (1, 1), -1
    for e in range(7):
        for d in range(7):
            p = poisson(e, ev_xg) * poisson(d, dep_xg)
            if p > en_p:
                en, en_p = (e, d), p
    return en


def virgul(x):
    return f"{x:.1f}".replace(".", ",")


def amblem(takim):
    kisa = kacis(ad(takim)[:3].upper())
    if takim.get("crest"):
        return f"<img src='{takim['crest']}' alt='{kisa}' width='46' height='46' style='object-fit:contain'>"
    return f"<b>{kisa}</b>"


STADYUM_ADI = {
    # Premier Lig
    "Arsenal": "Emirates Stadium", "Aston Villa": "Villa Park", "Bournemouth": "Dean Court",
    "Brentford": "Gtech Community Stadium", "Brighton": "Falmer Stadium", "Burnley": "Turf Moor",
    "Chelsea": "Stamford Bridge (stadium)", "Crystal Palace": "Selhurst Park", "Everton": "Everton Stadium",
    "Fulham": "Craven Cottage", "Leeds United": "Elland Road", "Liverpool": "Anfield",
    "Manchester City": "Etihad Stadium (Manchester)", "Manchester United": "Old Trafford",
    "Newcastle United": "St James' Park", "Nottingham Forest": "City Ground", "Sunderland": "Stadium of Light",
    "Tottenham Hotspur": "Tottenham Hotspur Stadium", "Spurs": "Tottenham Hotspur Stadium",
    "West Ham United": "London Stadium", "Wolverhampton Wanderers": "Molineux Stadium", "Wolves": "Molineux Stadium",
    "Leicester City": "King Power Stadium", "Southampton": "St Mary's Stadium", "Ipswich Town": "Portman Road",
    # La Liga
    "Real Madrid": "Santiago Bernabéu Stadium", "Barcelona": "Camp Nou", "Atletico Madrid": "Metropolitano Stadium",
    "Atletico de Madrid": "Metropolitano Stadium", "Sevilla": "Ramón Sánchez Pizjuán Stadium",
    "Real Betis": "Estadio Benito Villamarín", "Real Sociedad": "Anoeta Stadium", "Villarreal": "Estadio de la Cerámica",
    "Athletic Club": "San Mamés Stadium", "Athletic Bilbao": "San Mamés Stadium", "Valencia": "Mestalla Stadium",
    "Celta": "Estadio de Balaídos", "Getafe": "Coliseum Alfonso Pérez", "Osasuna": "El Sadar Stadium",
    "Rayo Vallecano": "Estadio de Vallecas", "Mallorca": "Estadi Mallorca Son Moix", "Girona": "Montilivi Stadium",
    "Alaves": "Mendizorrotza Stadium", "Espanyol": "RCDE Stadium", "Levante": "Ciutat de València Stadium",
    "Elche": "Estadio Martínez Valero", "Real Oviedo": "Estadio Carlos Tartiere", "Las Palmas": "Estadio de Gran Canaria",
    # Serie A
    "Internazionale": "San Siro", "Inter": "San Siro", "Milan": "San Siro", "Juventus": "Allianz Stadium (Turin)",
    "Napoli": "Stadio Diego Armando Maradona", "Roma": "Stadio Olimpico", "Lazio": "Stadio Olimpico",
    "Atalanta": "Gewiss Stadium", "Fiorentina": "Stadio Artemio Franchi (Florence)", "Bologna": "Stadio Renato Dall'Ara",
    "Torino": "Stadio Olimpico Grande Torino", "Udinese": "Bluenergy Stadium", "Genoa": "Stadio Luigi Ferraris",
    "Cagliari": "Unipol Domus", "Parma": "Stadio Ennio Tardini", "Como": "Stadio Giuseppe Sinigaglia",
    "Lecce": "Stadio Via del Mare", "Verona": "Stadio Marcantonio Bentegodi", "Sassuolo": "Mapei Stadium – Città del Tricolore",
    "Cremonese": "Stadio Giovanni Zini", "Pisa": "Arena Garibaldi – Stadio Romeo Anconetani",
    # Bundesliga
    "Bayern Munchen": "Allianz Arena", "Bayern Munich": "Allianz Arena", "Borussia Dortmund": "Westfalenstadion",
    "Bayer Leverkusen": "BayArena", "RB Leipzig": "Red Bull Arena (Leipzig)", "Eintracht Frankfurt": "Deutsche Bank Park",
    "Stuttgart": "MHPArena", "Freiburg": "Europa-Park Stadion", "Wolfsburg": "Volkswagen Arena",
    "Borussia Monchengladbach": "Borussia-Park", "Mainz": "Mewa Arena", "Hoffenheim": "PreZero Arena",
    "Augsburg": "WWK Arena", "Union Berlin": "Stadion An der Alten Försterei", "Werder Bremen": "Weserstadion",
    "Heidenheim": "Voith-Arena", "St Pauli": "Millerntor-Stadion", "Koln": "RheinEnergieStadion",
    "Hamburger": "Volksparkstadion", "Hamburg": "Volksparkstadion",
    # Süper Lig
    "Galatasaray": "RAMS Park", "Fenerbahce": "Şükrü Saracoğlu Stadium", "Besiktas": "Beşiktaş Stadium",
    "Trabzonspor": "Papara Park", "Basaksehir": "Başakşehir Fatih Terim Stadium", "Konyaspor": "Konya Metropolitan Municipality Stadium",
    "Samsunspor": "Samsun Yeni 19 Mayıs Stadium", "Antalyaspor": "Antalya Stadium", "Kasimpasa": "Recep Tayyip Erdoğan Stadium",
    "Goztepe": "Gürsel Aksel Stadium", "Alanyaspor": "Bahçeşehir Okulları Stadium", "Rizespor": "Çaykur Didi Stadium",
    "Kayserispor": "Kadir Has Stadium", "Gaziantep": "Kalyon Stadium", "Kocaelispor": "Kocaeli Stadium",
    "Genclerbirligi": "Eryaman Stadium", "Eyupspor": "Eyüpspor Stadium",
    # Şampiyonlar Ligi'ndeki diğer takımlar
    "Paris Saint Germain": "Parc des Princes", "PSG": "Parc des Princes", "Marseille": "Stade Vélodrome",
    "Monaco": "Stade Louis II", "Lille": "Stade Pierre-Mauroy", "Lyon": "Groupama Stadium",
    "Benfica": "Estádio da Luz", "Porto": "Estádio do Dragão", "Sporting CP": "Estádio José Alvalade",
    "Ajax": "Johan Cruyff Arena", "PSV": "Philips Stadion", "Feyenoord": "De Kuip",
    "Celtic": "Celtic Park", "Rangers": "Ibrox Stadium", "Club Brugge": "Jan Breydel Stadium",
    "Union Saint-Gilloise": "Stade Joseph Marien", "Anderlecht": "Lotto Park", "Salzburg": "Red Bull Arena (Salzburg)",
    "Copenhagen": "Parken Stadium", "Bodo Glimt": "Aspmyra Stadion", "Qarabag": "Azersun Arena",
    "Olympiacos": "Karaiskakis Stadium", "PAOK": "Toumba Stadium", "Slavia Praha": "Fortuna Arena",
    "Young Boys": "Wankdorf Stadium", "Dinamo Zagreb": "Stadion Maksimir", "Crvena Zvezda": "Rajko Mitić Stadium",
    "Red Star Belgrade": "Rajko Mitić Stadium", "Pafos": "Stelios Kyriakides Stadium", "Kairat": "Central Stadium (Almaty)",
    "Shakhtar Donetsk": "Arena Lviv", "Sturm Graz": "Merkur Arena", "Sparta Praha": "Generali Česká pojišťovna Arena",
}
STADYUM_DOSYA = "stadyum.json"
STADYUM_ONBELLEK = None
STAD_NORM = None


def stadyum_adres(takim):
    # Takım adından stadyumun Wikipedia sayfa başlığını bulur
    global STAD_NORM
    if STAD_NORM is None:
        STAD_NORM = {ad_sade(k): v for k, v in STADYUM_ADI.items()}
    adaylar = [a for a in (ad_sade(takim.get("name", "")), ad_sade(takim.get("shortName") or "")) if a]
    for a in adaylar:
        if a in STAD_NORM:
            return STAD_NORM[a]
    en, en_puan = None, 0
    for a in adaylar:
        for k, v in STAD_NORM.items():
            p = ad_benzerlik(a, k)
            if p > en_puan:
                en, en_puan = v, p
    return en if en_puan >= 0.85 else None


def stadyum_gorseli(takim):
    # Stadyum fotoğrafını Wikipedia'dan alır, stadyum.json'a kaydeder. Bulamazsa boş döner.
    global STADYUM_ONBELLEK
    baslik = stadyum_adres(takim)
    if not baslik:
        return ""
    if STADYUM_ONBELLEK is None:
        try:
            with open(STADYUM_DOSYA, encoding="utf-8") as f:
                STADYUM_ONBELLEK = json.load(f)
        except (FileNotFoundError, ValueError):
            STADYUM_ONBELLEK = {}
    if baslik in STADYUM_ONBELLEK:
        return STADYUM_ONBELLEK[baslik]
    url = ""
    try:
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "titles": baslik, "prop": "pageimages", "format": "json", "pithumbsize": 1280, "redirects": 1},
            headers={"User-Agent": "WinTips/1.0 (mac tahmin uygulamasi)"},
            timeout=20,
        )
        if r.status_code != 200:
            return ""
        for sayfa in r.json().get("query", {}).get("pages", {}).values():
            url = (sayfa.get("thumbnail") or {}).get("source", "")
    except Exception as hata:
        print("Stadyum görseli alınamadı:", baslik, hata)
        return ""
    STADYUM_ONBELLEK[baslik] = url
    with open(STADYUM_DOSYA, "w", encoding="utf-8") as f:
        json.dump(STADYUM_ONBELLEK, f, ensure_ascii=False, indent=1)
    return url


def detay_kart(s):
    en = en_iyi(s)
    gol25 = max([("2,5 Üst", s["ust"]), ("2,5 Alt", 100 - s["ust"])], key=lambda x: x[1])
    secimler = [("ms", en["ms"], "MAÇ SONUCU"), ("gol", gol25, "TOPLAM GOL"), ("kg", en["kg"], "KARŞILIKLI GOL")]
    guven = max(x[1][1] for x in secimler)
    seviye = "YÜKSEK" if guven >= 70 else ("ORTA" if guven >= 55 else "DÜŞÜK")
    sonuclar = [s["a"], s["b"], s["c"]]
    bugun = datetime.now(KARADAG).date()
    gun = "BUGÜN" if s["zaman"].date() == bugun else gun_etiketi(s["zaman"]).upper()
    saat = s["zaman"].strftime("%H:%M")
    ad_ev = kacis(ad(s["ev"]))
    ad_dep = kacis(ad(s["dep"]))
    ev_xg, dep_xg = s.get("ev_xg", 1.4), s.get("dep_xg", 1.1)
    sk_e, sk_d = olasi_skor(ev_xg, dep_xg)
    stad_url = stadyum_gorseli(s["ev"])
    stil = ""
    if stad_url:
        stil = " style=\"--stadyum:url('" + kacis(stad_url, quote=True) + "')\""

    h = f"<article class='hero-match-card'{stil}><div class='hero-spotlight'></div>"
    h += (
        "<header class='hero-topbar'><div class='hero-badge-group'><span class='neon-dot'></span>"
        "<div class='hero-title-wrap'><h2>MAÇ ANALİZİ</h2><p>YAPAY ZEKA TAHMİNİ • ORANLAR</p></div></div>"
        f"<span class='live-status-pill'>● %{guven} AI GÜVEN</span></header>"
    )
    h += "<div class='hero-stage'>"
    h += f"<div class='team-showcase'><div class='team-emblem-box'>{amblem(s['ev'])}</div><div><h3>{ad_ev}</h3><span class='team-sub-role'>Ev Sahibi</span></div></div>"
    h += (
        "<div class='center-prediction-hub'><span class='ai-chip'>AI TAHMİNİ</span><div class='vs-row'><span class='vs-text'>VS</span></div>"
        f"<div class='match-meta-info'>{gun} {saat} • {kacis(s['lig']).upper()}</div><div class='match-stadium-info'>Karadağ saati</div>"
        "<div class='ai-outcome-box'><div class='ai-outcome-label'>EN OLASI SKOR</div>"
        f"<div class='ai-predicted-score'>{sk_e} - {sk_d}</div>"
        f"<div class='prob-split-text'>{ad_ev.upper()} %{s['a']} &nbsp;|&nbsp; BERABERLİK %{s['b']} &nbsp;|&nbsp; {ad_dep.upper()} %{s['c']}</div>"
        f"<div class='confidence-header'>AI GÜVEN SKORU: %{guven} • {seviye} OLASILIK</div>"
        f"<div class='confidence-track'><div class='confidence-bar' style='width:{guven}%'></div></div></div></div>"
    )
    h += f"<div class='team-showcase'><div class='team-emblem-box'>{amblem(s['dep'])}</div><div><h3>{ad_dep}</h3><span class='team-sub-role'>Deplasman</span></div></div></div>"

    def ozet(takim, form, yuzde, xg, kazanir):
        renk = "neon" if kazanir else "danger"
        return (
            f"<div class='glass-subcard'><div class='subcard-team-header'><span class='mini-amblem'>{amblem(takim)}</span><span>{kacis(ad(takim))}</span></div>"
            f"<div class='stat-line'><span class='stat-key'>SON FORM:</span><span class='stat-val'>{form_yazisi(form)}</span></div>"
            f"<div class='stat-line'><span class='stat-key'>KAZANMA İHTİMALİ:</span><span class='stat-val {renk}'>%{yuzde}</span></div>"
            f"<div class='stat-line'><span class='stat-key'>BEKLENEN GOL:</span><span class='stat-val'>{virgul(xg)}</span></div>{eksik_html(takim, s)}</div>"
        )

    h += "<div class='hero-bottom-grid'>"
    h += ozet(s["ev"], s.get("form_ev", ""), s["a"], ev_xg, s["a"] >= s["c"])
    h += "<div class='bets-center-card'><div class='bets-title'>ÖNERİLEN EN İYİ TAHMİNLER</div><div class='odds-row'>"
    for grup, (etiket, y), baslik in secimler:
        tahmini = True
        oran = round(100 / max(y, 1), 2)
        if grup == "ms":
            fiyat = ms_fiyati(s, etiket)
            if fiyat:
                oran, tahmini = fiyat[0], False
        yazi = f"{etiket} @ {oran:.2f}" + ("*" if tahmini else "")
        alt = f"%{y} olasılık" if grup != "gol" else f"Beklenen toplam gol {virgul(ev_xg + dep_xg)}"
        h += (
            f"<button type='button' class='odd-btn' data-id='{s['id']}' data-grup='{grup}' data-pick='{etiket}' data-oran='{oran:.2f}' data-yazi='{yazi}' data-yuzde='{y}' data-lig='{kacis(s['lig'])}' "
            f"data-ev='{ad_ev}' data-dep='{ad_dep}' data-evtam='{kacis(s['ev']['name'], quote=True)}' data-deptam='{kacis(s['dep']['name'], quote=True)}' data-bas='{int(s['zaman'].timestamp() * 1000)}'>"
            f"<span class='odd-btn-label'>{baslik}</span><span class='odd-btn-val'>{yazi}</span><span class='odd-btn-sub'>{alt}</span></button>"
        )
    h += "</div>"
    h += "<p class='mk-not'>* işaretli oranlar tahminidir (yüzdeden hesaplandı), bahis sitesi oranı değildir.</p>"
    if EKSIK_YUKLENDI and s["lig"] == LIGLER.get("PL"):
        h += "<p class='mk-not'>Eksik oyuncular: Fantasy Premier League verisi, sadece Premier Lig. Sezonda en az 5 maçlık süre almış oyuncular gösterilir.</p>"
    d = s.get("deger")
    if d:
        h += (
            f"<p class='deger-not'>💎 <b>Değerli bahis:</b> {kacis(d['etiket'])} @ {d['oran']:.2f}. "
            f"Modelimiz bu seçime %{d['yuzde']} veriyor. Oran buna göre yüksek (yaklaşık +%{d['fark']} fark).</p>"
        )
    h += "</div>"
    h += ozet(s["dep"], s.get("form_dep", ""), s["c"], dep_xg, s["c"] > s["a"])
    return h + "</div></article>"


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


DEGER_ESIK = 0.08  # modelin olasılığı x oran - 1 en az %8 ise "değerli" say


def deger_bul(m, olay):
    # Saf model olasılığını piyasa oranıyla karşılaştırır. En yüksek farklı seçimi m["deger"] içine yazar.
    mp = m.get("m_p")
    if not mp:
        return
    p1, px, p2, ust = mp
    adaylar = [("MS 1", p1, olay["f"][0]), ("MS X", px, olay["f"][1]), ("MS 2", p2, olay["f"][2])]
    t = olay.get("t")
    if t and t[0] == 2.5:
        adaylar += [("2,5 Üst", ust, t[1]), ("2,5 Alt", 1 - ust, t[2])]
    en_iyi_ = max(((e, p, o, p * o - 1) for e, p, o in adaylar), key=lambda x: x[3])
    if en_iyi_[3] >= DEGER_ESIK:
        m["deger"] = {"etiket": en_iyi_[0], "yuzde": round(en_iyi_[1] * 100), "oran": en_iyi_[2], "fark": round(en_iyi_[3] * 100)}


def piyasayi_uygula(tum):
    sayac = 0
    toplam_sayac = 0
    for m in tum:
        olay = piyasa_olayini_bul(m)
        if not olay:
            continue
        p = [1 / x for x in olay["f"]]
        t = sum(p)
        deger_bul(m, olay)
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
    global PERF
    PERF = performans_html(kuponlar)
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


def takim_formu(kod, takim):
    f = FORMLAR.get(kod, {})
    for ad_ in (takim.get("name"), takim.get("shortName")):
        if ad_ in f:
            return f[ad_]
    sade = {ad_sade(k): v for k, v in f.items()}
    for ad_ in (takim.get("name"), takim.get("shortName")):
        if ad_ and ad_sade(ad_) in sade:
            return sade[ad_sade(ad_)]
    return ""


def puan_html(puanlar):
    html = ""
    for kod, ad_lig in LIGLER.items():
        tablolar = puanlar.get(kod)
        if not tablolar:
            continue
        html += f"<div class='puan-lig' data-lig='{ad_lig}'>"
        html += f"<div class='puan-baslik'><b>{ad_lig}</b></div>"
        for t in tablolar:
            if len(tablolar) > 1 and t.get("group"):
                html += f"<div class='puan-grup'>{t['group'].replace('_', ' ')}</div>"
            html += "<table class='tablo puan-tablo'>"
            html += "<colgroup><col style='width:26px'><col><col style='width:26px'><col style='width:26px'><col style='width:26px'><col style='width:26px'><col style='width:36px'><col style='width:30px'><col style='width:128px'></colgroup>"
            html += "<tr><th>#</th><th>Takım</th><th>O</th><th>G</th><th>B</th><th>M</th><th>Av</th><th>P</th><th>Son 5 Maç</th></tr>"
            for r in t["table"]:
                takim = r["team"]
                isim = takim.get("shortName") or takim.get("name", "")
                logo = f"<img src='{takim['crest']}' alt=''>" if takim.get("crest") else ""
                av = r["goalDifference"]
                av = f"+{av}" if av > 0 else str(av)
                html += (
                    f"<tr><td>{r['position']}</td><td class='pt-takim'>{logo}{isim}</td>"
                    f"<td>{r['playedGames']}</td><td>{r['won']}</td><td>{r['draw']}</td><td>{r['lost']}</td>"
                    f"<td>{av}</td><td><b>{r['points']}</b></td>"
                    f"<td class='pt-form'><div class='form'>{form_kutulari(takim_formu(kod, takim))}</div></td></tr>"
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
eksikleri_yukle()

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
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Exo+2:wght@500;700;800&family=Inter:wght@400;500;600;700;800;900&family=JetBrains+Mono:wght@500;700;800&display=swap" rel="stylesheet">
<style>
:root { --bg: #04070d; --panel: #0a1119; --panel2: #101a25; --cizgi: #16262b; --yesil: #22e06f; --yesil-koyu: #12994a; --gri: #2a2f36; --yazi: #e6edf3; --soluk: #7d8793; --kirmizi: #e23b45; --sari: #e8b923; }
* { box-sizing: border-box; }
body { margin: 0; font-family: 'Segoe UI', Arial, sans-serif; color: var(--yazi); background-color: var(--bg); background-image: radial-gradient(900px 420px at 70% -80px, rgba(20,160,140,0.22), transparent 70%), radial-gradient(700px 400px at 0% 100%, rgba(34,224,111,0.07), transparent 70%); background-attachment: fixed; min-height: 100vh; }
h1, h2, h3, .baslik-font { font-family: 'Exo 2', 'Segoe UI', sans-serif; }
.uygulama { display: flex; gap: 18px; padding: 18px; min-height: 100vh; }

/* sol menu */
.uygulama { display: flex; gap: 0; padding: 0; min-height: 100vh; }
.yan { flex: 0 0 200px; position: sticky; top: 0; align-self: flex-start; height: 100vh; background: rgba(7,13,19,0.92); border-right: 1px solid var(--cizgi); padding: 16px 12px; display: flex; flex-direction: column; }
.logo { display: flex; align-items: center; gap: 10px; padding: 4px 6px 18px; margin-bottom: 8px; }
.logo img { width: 42px; height: 42px; object-fit: contain; }
.logo-yazi span { display: block; font-family: 'Exo 2', sans-serif; font-weight: 800; font-size: 23px; line-height: 1.05; }
.logo-yazi span b { color: var(--yesil); }
.logo-yazi small { display: block; margin-top: 2px; font-size: 8px; letter-spacing: 0.1em; color: var(--soluk); }
.menu { display: flex; flex-direction: column; gap: 6px; }
.menu button { display: flex; align-items: center; gap: 12px; width: 100%; padding: 11px 14px; background: none; border: 1px solid transparent; border-radius: 10px; color: #aab4be; font-size: 14px; cursor: pointer; text-align: left; font-family: inherit; }
.menu button svg { width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; flex: none; }
.menu button:hover { color: white; background: var(--panel2); }
.menu button.aktif { color: white; border-color: var(--yesil); background: rgba(34,224,111,0.08); box-shadow: 0 0 14px rgba(34,224,111,0.25); }
.yan-alt { margin-top: auto; font-size: 12px; color: var(--soluk); padding: 10px 6px 0; border-top: 1px solid var(--cizgi); }

/* ana alan */
.ana-kap { flex: 1; min-width: 0; display: flex; gap: 22px; align-items: flex-start; padding: 18px 22px 40px; }
.ana { flex: 1; min-width: 0; max-width: none; margin: 0; }
.ust-bar { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 16px; }
.ara { flex: 0 1 420px; display: flex; align-items: center; gap: 8px; background: var(--panel); border: 1px solid var(--cizgi); border-radius: 10px; padding: 0 14px; }
.ara svg { width: 18px; height: 18px; fill: none; stroke: var(--soluk); stroke-width: 2; stroke-linecap: round; }
.ara input { flex: 1; background: none; border: none; outline: none; color: var(--yazi); font-size: 14px; padding: 12px 0; font-family: inherit; min-width: 0; }
.guncelleme { color: var(--soluk); font-size: 12px; text-align: right; }

/* tarih seridi */
.gun-seridi { display: flex; gap: 10px; overflow-x: auto; padding: 4px 2px 14px; margin-bottom: 8px; scrollbar-width: thin; }
.gun { flex: none; padding: 8px 18px; border-radius: 999px; background: var(--panel); border: 1px solid var(--cizgi); color: #aab4be; font-size: 13px; cursor: pointer; font-family: inherit; }
.gun:hover { color: white; }
.gun.aktif { color: #04110a; font-weight: 700; border-color: var(--yesil); background: var(--yesil); box-shadow: 0 0 16px rgba(34,224,111,0.45); }

/* 3 buyuk kart */
.kartlar3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin: 6px 0 26px; }
.kart3 { position: relative; display: flex; align-items: center; gap: 14px; padding: 20px 18px; text-align: left; border-radius: 16px; cursor: pointer; color: white; border: 1.5px solid transparent; font-family: inherit; overflow: hidden; background: #0a131a; transition: transform .2s ease, filter .2s ease; }
.kart3:hover { transform: translateY(-2px); }
.kart3 h2 { margin: 0 0 4px; font-size: 19px; letter-spacing: 1.5px; text-transform: uppercase; }
.kart3 .altyazi { display: block; font-size: 13px; color: #9aa7b3; }
.sekil { width: 46px; height: 46px; flex: none; border-radius: 12px; display: flex; align-items: center; justify-content: center; }
.sekil svg { width: 24px; height: 24px; fill: none; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.k-mavi { border-color: #22e06f; background: linear-gradient(135deg, #0b2418, #0a131a); box-shadow: 0 0 18px rgba(34,224,111,0.18); }
.k-mavi .sekil { background: rgba(34,224,111,0.2); } .k-mavi svg { stroke: #4ade80; }
.k-mor { border-color: #a855f7; background: linear-gradient(135deg, #1d0f2e, #0a131a); box-shadow: 0 0 18px rgba(168,85,247,0.2); }
.k-mor .sekil { background: rgba(168,85,247,0.22); } .k-mor svg { stroke: #c084fc; }
.k-yesil { border-color: #22d3ee; background: linear-gradient(135deg, #08242b, #0a131a); box-shadow: 0 0 18px rgba(34,211,238,0.18); }
.k-yesil .sekil { background: rgba(34,211,238,0.2); } .k-yesil svg { stroke: #67e8f9; }
.kart3.secili { filter: brightness(1.2); outline: 2px solid rgba(255,255,255,0.14); outline-offset: 2px; }
@media (max-width: 860px) { .ana-kap { display: block; padding: 0; } }

/* gorunumler */
.gorunum { display: none; }
.gorunum.acik { display: block; }
.bolum-baslik { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin: 0 0 14px; }
.bolum-baslik h2 { margin: 0; font-size: 26px; letter-spacing: 1px; }
select { font-size: 14px; padding: 9px 12px; background: var(--panel); color: var(--yazi); border: 1px solid var(--cizgi); border-radius: 10px; font-family: inherit; }

/* mac tablosu */
.bolum-baslik h2 .nokta { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: var(--yesil); box-shadow: 0 0 10px var(--yesil); margin-right: 10px; vertical-align: middle; }
.bolum-baslik h2 .sayi { display: inline-block; margin-left: 8px; padding: 2px 10px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--cizgi); font-size: 13px; letter-spacing: 0; font-family: 'Segoe UI', sans-serif; color: #cbd5df; vertical-align: middle; }
.tablo-kap { background: none; border: none; padding: 0; overflow-x: auto; }
.tablo-ic { min-width: 760px; }
.satir { display: grid; grid-template-columns: 70px minmax(220px, 1fr) 174px 210px 50px; align-items: center; gap: 8px; padding: 14px 12px; margin-bottom: 12px; border-radius: 16px; background: linear-gradient(180deg, #0d1822, #0a131b); border: 1px solid #16262b; cursor: pointer; }
.satir:hover { border-color: rgba(34,224,111,0.5); background: #0c1b19; }
.satir:focus-visible { outline: 2px solid var(--yesil); outline-offset: 2px; }
.tarih { text-align: center; line-height: 1.25; }
.tarih b { font-size: 20px; display: block; }
.tarih small { color: var(--soluk); font-size: 11px; display: block; }
.lig-hap { display: inline-flex; align-items: center; gap: 5px; margin-top: 8px; padding: 3px 8px; border-radius: 999px; background: rgba(255,255,255,0.06); border: 1px solid var(--cizgi); font-size: 10px; color: #cbd5df; white-space: nowrap; }
.lig-hap img { width: 14px; height: 10px; object-fit: cover; border-radius: 2px; }
.mac { min-width: 0; }
.tk-satir { display: grid; grid-template-columns: 1fr 24px auto 24px 1fr; align-items: center; gap: 6px; font-size: 14px; font-weight: 700; }
.tk-satir .ev { text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tk-satir .dep { text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tk-satir img { width: 24px; height: 24px; object-fit: contain; }
.tk-satir .vs { color: var(--soluk); font-size: 11px; font-weight: 400; }
.deger-rozet { display: inline-block; margin-top: 8px; padding: 3px 9px; border-radius: 999px; font-size: 11px; color: #ffd76a; background: rgba(255,200,60,0.10); border: 1px solid rgba(255,200,60,0.45); }
.deger-rozet small { color: #aab4be; }
.eksik-rozet { display: inline-block; margin: 8px 0 0 6px; padding: 3px 9px; border-radius: 999px; font-size: 11px; color: #ff9aa0; background: rgba(226,59,69,0.10); border: 1px solid rgba(226,59,69,0.45); }
.eksik-kutu { margin-top: 10px; font-size: 12px; }
.eksik-kutu ul { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.eksik-kutu li { display: flex; justify-content: space-between; gap: 8px; color: #e6edf3; }
.eksik-kutu small { font-size: 11px; }
.eksik-kutu .e-i, .eksik-kutu .e-s { color: #ff8a8f; }
.eksik-kutu .e-d { color: #ffd76a; }
.eksik-yok { color: var(--yesil); }
.deger-not { margin: 8px 0 0; font-size: 12px; color: #ffd76a; }
.form-satir { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 8px; }
.form { display: flex; justify-content: center; gap: 3px; min-height: 16px; }
.fk { font-style: normal; width: 16px; height: 16px; border-radius: 3px; display: flex; align-items: center; justify-content: center; font-size: 9px; font-weight: 800; color: #04110a; }
.fk.fG { background: #22e06f; }
.fk.fB { background: #fbbf24; }
.fk.fM { background: #ff4d5a; color: white; }
.halkalar { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.hk-kol { display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0; }
.hk-ust { font-size: 10px; color: var(--soluk); }
.hk-alt { font-size: 10px; color: #aab4be; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.halka { --c: #22e06f; position: relative; width: 48px; height: 48px; border-radius: 50%; display: grid; place-items: center; background: conic-gradient(var(--c) calc(var(--p) * 1%), rgba(255,255,255,0.1) 0); }
.halka::before { content: ''; position: absolute; inset: 5px; border-radius: 50%; background: #0b151d; }
.halka b { position: relative; font-size: 12px; }
.halka.hg { --c: #22e06f; }
.halka.hs { --c: #e8b923; }
.halka.hk { --c: #e23b45; }
.kutular { display: grid; grid-template-columns: repeat(4, 48px); gap: 6px; }
.kb { text-align: center; border-radius: 10px; padding: 7px 2px; background: rgba(18,153,74,0.14); border: 1px solid rgba(34,224,111,0.35); min-width: 0; }
.kb.en { background: rgba(34,224,111,0.28); border-color: var(--yesil); box-shadow: 0 0 10px rgba(34,224,111,0.3); }
.kb.ozet { background: rgba(255,255,255,0.05); border-color: var(--cizgi); }
.kb-et { display: block; font-size: 9px; color: var(--soluk); margin-bottom: 3px; }
.kb b { display: block; font-size: 11px; line-height: 1.15; }
.kb small { display: block; font-size: 9px; color: #aab4be; margin-top: 2px; }
.filtre-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 16px; margin: 0 0 14px; padding: 10px 12px; border-radius: 12px; background: var(--panel); border: 1px solid var(--cizgi); font-size: 13px; color: #aab4be; }
.filtre-bar label { display: flex; align-items: center; gap: 8px; }
.filtre-bar select { padding: 6px 8px; font-size: 13px; }
.filtre-bar .f-onay { cursor: pointer; color: #ffd76a; }
.filtre-bar input[type=checkbox] { width: 16px; height: 16px; accent-color: var(--yesil); }
.f-temizle { margin-left: auto; padding: 6px 14px; border-radius: 999px; border: 1px solid var(--cizgi); background: var(--panel2); color: var(--yazi); font-size: 13px; font-family: inherit; cursor: pointer; }
.f-temizle[hidden] { display: none; }
.f-temizle:hover { border-color: var(--yesil); }
.bos-mesaj { display: none; text-align: center; color: var(--soluk); padding: 34px 0; }

/* sag kupon paneli */
.sag { display: none; flex: 0 0 260px; position: sticky; top: 18px; max-height: calc(100vh - 36px); overflow-y: auto; background: #0a1219; border: 1px solid var(--cizgi); border-radius: 16px; padding: 14px; }
@media (min-width: 1320px) { body[data-v="maclar"] .sag { display: block; } }
.sag-ust { display: flex; align-items: center; gap: 8px; font-weight: 600; font-size: 15px; margin-bottom: 12px; }
.sag-x { margin-left: auto; width: 32px; height: 32px; background: none; border: none; color: var(--soluk); font-size: 20px; cursor: pointer; }
.sag-x:hover { color: white; }
.sg-kart { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 8px; align-items: center; margin-bottom: 8px; padding: 9px 10px; border: 1px solid var(--cizgi); border-radius: 10px; background: #0d1822; font-size: 13px; }
.sg-kart b { font-weight: 600; }
.sg-kart small { color: var(--soluk); font-size: 11px; grid-column: 1; }
.sg-yuzde { color: var(--yesil); font-weight: 700; text-align: right; }
.sg-sil { grid-column: 2; justify-self: end; width: 28px; height: 28px; background: none; border: none; color: var(--soluk); font-size: 16px; cursor: pointer; }
.sg-sil:hover { color: var(--kirmizi); }
.sg-alt { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--cizgi); }
.sg-sat { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 13px; color: #aab4be; }
.sg-sat b { color: white; font-size: 15px; }
.sg-sat b.yesil-y { color: var(--yesil); background: none; }
.sg-paylas { width: 100%; margin-top: 6px; padding: 12px; border: none; border-radius: 10px; background: var(--yesil); color: #04110a; font-family: inherit; font-weight: 800; font-size: 13px; cursor: pointer; min-height: 44px; }
.sg-paylas:hover { background: #33ff9f; }

/* kuponlar */
.kuponlar h2, .performans h2 { margin: 0 0 12px; font-size: 24px; letter-spacing: 1px; }
.kuponlar h2 small { font-size: 12px; font-weight: normal; color: var(--soluk); margin-left: 8px; font-family: 'Segoe UI', sans-serif; letter-spacing: 0; }
.kupon-izgara { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 18px; }
.kupon { background: var(--panel); border: 1px solid var(--cizgi); border-top: 3px solid var(--yesil); border-radius: 18px; padding: 18px; }
.kupon.tuttu { border-top-color: var(--yesil); }
.kupon.tutmadi { border-top-color: var(--kirmizi); }
.kupon.bekliyor { border-top-color: #c026d3; }
.kupon-baslik { font-family: 'Exo 2', sans-serif; font-weight: 700; font-size: 18px; margin-bottom: 8px; }
.rozet { float: right; font-family: 'Segoe UI', sans-serif; font-size: 12px; padding: 3px 10px; border-radius: 10px; color: white; background: #3b4350; font-weight: 400; }
.rozet.tuttu { background: var(--yesil-koyu); }
.rozet.tutmadi { background: var(--kirmizi); }
.bacak { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--cizgi); min-height: 74px; }
.bilgi b { display: block; font-size: 15px; }
.bilgi small { display: block; color: var(--soluk); font-size: 12px; white-space: nowrap; }
.secim-kutu { display: grid; grid-template-columns: 62px 54px 42px 20px; align-items: center; gap: 8px; white-space: nowrap; }
.tahmin { font-weight: bold; font-size: 14px; text-align: right; }
.secim-kutu .oran { text-align: center; padding: 5px 0; }
.secim-kutu .ikon { text-align: center; }
.oran { background: var(--gri); color: #e8f7ee; font-weight: bold; font-size: 14px; padding: 5px 8px; border-radius: 6px; }
.oran.bos { background: none; }
.kutu { text-align: center; color: white; font-weight: bold; border-radius: 6px; padding: 5px 0; font-size: 14px; }
.yesil { background: var(--yesil-koyu); }
.sari { background: #b8921a; }
.kirmizi { background: #b3303a; }
.ikon { font-size: 16px; }
.kupon-toplam { margin-top: 14px; padding: 10px; border-radius: 12px; text-align: center; background: linear-gradient(135deg, #0b2a1b, #0f3a2a); border: 1px solid rgba(34,224,111,0.35); }
.kupon-toplam b { color: var(--yesil); font-size: 20px; margin-left: 6px; }
.oran-toplam { display: block; margin-top: 6px; font-size: 14px; }
.oran-toplam b { font-size: 20px; }
.kupon-not { color: var(--soluk); font-size: 12px; margin: 10px 0 0; }
.alt-baslik { margin: 26px 0 12px; font-size: 18px; color: var(--yesil); }
details summary { cursor: pointer; font-weight: bold; margin: 22px 0 12px; }

/* performans */
.stat-izgara { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; }
.stat { background: var(--panel); border: 1px solid var(--cizgi); border-radius: 14px; padding: 16px; text-align: center; }
.stat b { display: block; font-size: 28px; font-family: 'Exo 2', sans-serif; color: var(--yesil); }
.stat span { color: var(--soluk); font-size: 13px; }
.tablo { width: 100%; margin-top: 14px; background: var(--panel); border-radius: 14px; border-collapse: collapse; overflow: hidden; border: 1px solid var(--cizgi); }
.tablo th, .tablo td { padding: 10px 12px; text-align: center; border-bottom: 1px solid var(--cizgi); font-size: 14px; }
.tablo th { background: var(--panel2); color: #aab4be; font-weight: 600; }

/* puan durumu */
.puan-baslik { display: none; }
.puan-kap { max-width: 600px; margin: 0 auto; }
.puan-ust { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 8px; }
.puan-kap h2 { margin: 0; font-size: 26px; letter-spacing: 1px; }
.tablo.puan-tablo td.pt-form { padding: 8px 2px; }
.puan-grup { margin-top: 14px; color: var(--yesil); font-size: 13px; font-weight: 600; }
.tablo.puan-tablo { margin-top: 8px; table-layout: fixed; max-width: 680px; }
.tablo.puan-tablo th:nth-child(2) { text-align: left; }
.tablo.puan-tablo th, .tablo.puan-tablo td { padding: 8px 4px; font-size: 13px; }
.tablo.puan-tablo td.pt-takim { text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.puan-tablo img { width: 18px; height: 18px; object-fit: contain; vertical-align: middle; margin-right: 8px; }

/* maç detay kartı */
.satir { cursor: pointer; }
.satir:focus-visible { outline: 2px solid var(--yesil); outline-offset: 2px; }
.modal { position: fixed; inset: 0; z-index: 50; display: none; align-items: center; justify-content: center; padding: 16px; background: rgba(2,5,9,0.78); backdrop-filter: blur(6px); }
.modal.acik { display: flex; }
.modal-ic { position: relative; width: 100%; max-width: 1120px; max-height: 94vh; overflow-y: auto; border-radius: 26px; animation: modalGir .22s ease-out; }
@keyframes modalGir { from { opacity: 0; transform: translateY(14px) scale(.97); } to { opacity: 1; transform: none; } }
.modal-x { position: absolute; top: 12px; right: 14px; z-index: 6; width: 44px; height: 44px; border-radius: 50%; background: rgba(0,0,0,.55); border: 1px solid rgba(255,255,255,.18); color: #e6edf3; font-size: 22px; cursor: pointer; }
.modal-x:hover { border-color: var(--yesil); }
body.kilit { overflow: hidden; }
.hero-match-card { --neon-green: #00ff88; font-family: 'Inter', -apple-system, 'Segoe UI', sans-serif; position: relative; border-radius: 26px; color: #f8fafc; background: radial-gradient(circle at 50% 0%, rgba(0,255,136,.16), transparent 55%), linear-gradient(180deg, rgba(10,16,24,.65) 0%, rgba(7,11,16,.94) 75%, #070b10 100%), var(--stadyum, none) center/cover no-repeat, #070b10; border: 1.5px solid rgba(0,255,136,.35); box-shadow: 0 25px 60px -15px rgba(0,0,0,.85), 0 0 35px rgba(0,255,136,.14), inset 0 0 30px rgba(0,255,136,.06); overflow: hidden; transition: border-color .35s ease, box-shadow .4s ease; isolation: isolate; }
.hero-match-card * { box-sizing: border-box; }
.hero-match-card::before { content: ''; position: absolute; top: 0; left: 15%; right: 15%; height: 2px; background: linear-gradient(90deg, transparent, var(--neon-green), transparent); opacity: .75; transition: left .45s ease, right .45s ease, opacity .35s ease; z-index: 3; }
.hero-spotlight { position: absolute; inset: 0; pointer-events: none; background: radial-gradient(520px circle at var(--mx, 50%) var(--my, 30%), rgba(0,255,136,.14), transparent 65%); opacity: 0; transition: opacity .35s ease; z-index: 1; }
.hero-match-card:hover { border-color: rgba(0,255,136,.85); box-shadow: 0 32px 70px -12px rgba(0,0,0,.92), 0 0 48px rgba(0,255,136,.32), inset 0 0 35px rgba(0,255,136,.1); }
.hero-match-card:hover::before { left: 4%; right: 4%; opacity: 1; }
.hero-match-card:hover .hero-spotlight { opacity: 1; }
.hero-topbar { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 18px 76px 18px 26px; border-bottom: 1px solid rgba(255,255,255,.06); background: rgba(7,11,16,.45); backdrop-filter: blur(10px); }
.hero-badge-group { display: flex; align-items: center; gap: 12px; }
.neon-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--neon-green); box-shadow: 0 0 12px var(--neon-green); animation: pulseNeon 2s infinite; flex: none; }
@keyframes pulseNeon { 0%, 100% { transform: scale(1); opacity: 1; } 50% { transform: scale(1.25); opacity: .7; } }
.hero-title-wrap h2 { margin: 0; font-size: 14px; font-weight: 800; letter-spacing: .06em; color: #fff; font-family: 'Inter', sans-serif; }
.hero-title-wrap p { margin: 2px 0 0; font-family: 'JetBrains Mono', monospace; font-size: 11px; color: #94a3b8; letter-spacing: .05em; }
.live-status-pill { font-family: 'JetBrains Mono', monospace; font-size: 11px; font-weight: 700; padding: 6px 12px; border-radius: 999px; background: rgba(0,255,136,.12); border: 1px solid rgba(0,255,136,.4); color: var(--neon-green); white-space: nowrap; }
.hero-stage { position: relative; z-index: 2; padding: 28px 26px 20px; display: grid; grid-template-columns: 1fr minmax(280px, 420px) 1fr; align-items: center; gap: 20px; }
.bg-watermark-code { position: absolute; top: 22px; font-size: clamp(64px, 10vw, 128px); font-weight: 900; letter-spacing: -.04em; color: transparent; -webkit-text-stroke: 1.5px rgba(255,255,255,.11); user-select: none; pointer-events: none; z-index: 0; }
.bg-watermark-left { left: 32px; } .bg-watermark-right { right: 32px; }
.team-showcase { position: relative; z-index: 2; display: flex; flex-direction: column; align-items: center; text-align: center; gap: 12px; }
.team-emblem-box { width: 82px; height: 82px; border-radius: 22px; background: rgba(15,23,34,.78); backdrop-filter: blur(12px); border: 1px solid rgba(255,255,255,.14); display: flex; align-items: center; justify-content: center; box-shadow: 0 12px 28px rgba(0,0,0,.5); transition: transform .35s ease, border-color .35s ease, box-shadow .35s ease; font-size: 18px; }
.hero-match-card:hover .team-emblem-box { border-color: rgba(0,255,136,.45); box-shadow: 0 0 24px rgba(0,255,136,.18); transform: translateY(-3px); }
.team-showcase h3 { margin: 0; font-size: 20px; font-weight: 800; letter-spacing: -.01em; color: #fff; font-family: 'Inter', sans-serif; }
.team-sub-role { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: #94a3b8; text-transform: uppercase; letter-spacing: .08em; }
.center-prediction-hub { position: relative; z-index: 2; display: flex; flex-direction: column; align-items: center; text-align: center; }
.ai-chip { font-family: 'JetBrains Mono', monospace; font-size: 10px; font-weight: 700; letter-spacing: .08em; padding: 4px 12px; border-radius: 999px; background: rgba(0,255,136,.12); border: 1px solid rgba(0,255,136,.45); color: var(--neon-green); margin-bottom: 10px; }
.vs-row { display: flex; align-items: center; gap: 18px; margin-bottom: 8px; }
.vs-text { font-size: 32px; font-weight: 900; letter-spacing: .04em; color: #fff; text-shadow: 0 0 24px rgba(0,255,136,.35); }
.match-meta-info { font-size: 12px; font-weight: 600; color: #e2e8f0; margin-bottom: 2px; }
.match-stadium-info { font-size: 11px; color: #94a3b8; margin-bottom: 16px; }
.ai-outcome-box { width: 100%; background: rgba(12,18,26,.82); backdrop-filter: blur(16px); border: 1px solid rgba(255,255,255,.1); border-radius: 18px; padding: 16px 20px; box-shadow: 0 15px 35px rgba(0,0,0,.55); }
.ai-outcome-label { font-family: 'JetBrains Mono', monospace; font-size: 10px; letter-spacing: .08em; color: #94a3b8; }
.ai-predicted-score { font-family: 'JetBrains Mono', monospace; font-size: 34px; font-weight: 800; color: var(--neon-green); text-shadow: 0 0 22px rgba(0,255,136,.45); margin: 4px 0 6px; line-height: 1.1; }
.prob-split-text { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: #cbd5e1; margin-bottom: 12px; }
.confidence-header { font-family: 'JetBrains Mono', monospace; font-size: 11px; font-weight: 700; color: var(--neon-green); margin-bottom: 6px; }
.confidence-track { width: 100%; height: 7px; border-radius: 999px; background: rgba(255,255,255,.08); overflow: hidden; }
.confidence-bar { height: 100%; border-radius: 999px; background: linear-gradient(90deg, #059669, #00ff88); box-shadow: 0 0 14px rgba(0,255,136,.7); transition: filter .3s ease; }
.hero-match-card:hover .confidence-bar { filter: brightness(1.18); }
.hero-bottom-grid { position: relative; z-index: 2; padding: 0 26px 26px; display: grid; grid-template-columns: 1fr 1.45fr 1fr; gap: 16px; align-items: stretch; }
.glass-subcard { background: rgba(14,21,30,.72); backdrop-filter: blur(16px); border: 1px solid rgba(255,255,255,.09); border-radius: 18px; padding: 16px 18px; display: flex; flex-direction: column; justify-content: space-between; }
.subcard-team-header { display: flex; align-items: center; gap: 10px; font-size: 15px; font-weight: 700; color: #fff; margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid rgba(255,255,255,.06); }
.mini-amblem { width: 26px; height: 26px; display: flex; align-items: center; justify-content: center; font-size: 11px; }
.mini-amblem img { width: 26px; height: 26px; }
.stat-line { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; margin-bottom: 7px; }
.stat-line:last-child { margin-bottom: 0; }
.stat-key { color: #94a3b8; font-weight: 500; }
.stat-val { font-family: 'JetBrains Mono', monospace; font-weight: 700; color: #f1f5f9; }
.stat-val.neon { color: var(--neon-green); } .stat-val.danger { color: #f87171; }
.f-G { color: #00ff88; } .f-M { color: #ff4d5a; } .f-B { color: #fbbf24; }
.bets-center-card { background: rgba(12,19,28,.85); backdrop-filter: blur(18px); border: 1px solid rgba(0,255,136,.22); border-radius: 18px; padding: 14px 16px; display: flex; flex-direction: column; justify-content: space-between; gap: 12px; }
.bets-title { text-align: center; font-family: 'JetBrains Mono', monospace; font-size: 11px; font-weight: 700; letter-spacing: .08em; color: #94a3b8; }
.odds-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.odd-btn { background: rgba(255,255,255,.03); border: 1px solid rgba(255,255,255,.09); border-radius: 12px; padding: 10px 8px; text-align: center; cursor: pointer; transition: all .25s ease; color: #fff; font-family: inherit; min-height: 44px; }
.odd-btn:hover { background: rgba(0,255,136,.1); border-color: rgba(0,255,136,.45); transform: translateY(-2px); }
.odd-btn.kuponda { background: rgba(0,255,136,.16); border-color: var(--neon-green); box-shadow: 0 0 18px rgba(0,255,136,.25), inset 0 0 10px rgba(0,255,136,.12); }
.odd-btn-label { display: block; font-size: 10px; color: #94a3b8; margin-bottom: 3px; }
.odd-btn.kuponda .odd-btn-label::after { content: ' ✓'; color: var(--neon-green); font-weight: 700; }
.odd-btn-val { display: block; font-family: 'JetBrains Mono', monospace; font-size: 13px; font-weight: 800; color: #fff; text-transform: uppercase; }
.odd-btn.kuponda .odd-btn-val { color: var(--neon-green); }
.odd-btn-sub { display: block; font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--neon-green); margin-top: 2px; }
.mk-not { margin: 0; font-size: 11px; color: #94a3b8; text-align: center; }
@media (max-width: 960px) {
  .hero-stage { grid-template-columns: 1fr; gap: 22px; }
  .hero-bottom-grid { grid-template-columns: 1fr; }
  .bg-watermark-code { font-size: 72px; top: 16px; }
  .odds-row { grid-template-columns: 1fr; }
}

.kp-hazir { max-width: 360px; margin-bottom: 22px; background: #0a1219; border: 1px solid var(--cizgi); border-radius: 16px; padding: 14px; }
.kp-alt-baslik { margin: 0 0 12px; font-family: 'Exo 2', sans-serif; font-size: 18px; color: var(--yesil); }
.kayit-izgara { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; }
.kayit { background: var(--panel); border: 1px solid var(--cizgi); border-top: 3px solid var(--yesil); border-radius: 16px; padding: 14px 16px; }
.kayit-ust { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 12px; color: var(--soluk); }
.kayit-durum { font-weight: 700; font-size: 13px; margin-left: auto; margin-right: 8px; }
.kayit-durum.tuttu { color: var(--yesil); }
.kayit-durum.yatti { color: var(--kirmizi); }
.kayit-mac { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 10px; padding: 9px 0; border-bottom: 1px solid var(--cizgi); font-size: 14px; }
.kayit-mac small { grid-column: 1 / -1; color: var(--soluk); font-size: 11px; }
.kayit-mac .canli-mac { color: #ffd76a; font-size: 12px; font-weight: 600; }
.kayit-mac .canli-mac.canli { color: #ff8a8f; }
.canli-mac[hidden] { display: none; }
.kayit-canli { margin-top: 8px; padding: 6px 10px; border-radius: 8px; background: rgba(226,59,69,0.12); border: 1px solid rgba(226,59,69,0.45); color: #ff8a8f; font-size: 13px; font-weight: 700; }
.kayit-canli[hidden] { display: none; }
.kayit-mac .p { font-weight: 700; color: var(--yesil); text-align: right; white-space: nowrap; }
.kayit-alt { display: flex; justify-content: space-between; gap: 10px; margin-top: 12px; padding: 10px 12px; border-radius: 10px; background: linear-gradient(135deg, #0b2a1b, #0f3a2a); border: 1px solid rgba(34,224,111,0.35); font-size: 13px; color: #cbd5df; }
.kayit-alt b { color: var(--yesil); font-size: 16px; }
.kayit-bahis { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 10px; font-size: 13px; color: #cbd5df; }
.kayit-bahis input { width: 90px; margin-left: 6px; padding: 6px 8px; border-radius: 8px; border: 1px solid var(--cizgi); background: var(--panel2); color: var(--yazi); font-size: 14px; }
.kayit-kar { font-size: 15px; }
.kasa { margin: 0 0 20px; padding: 14px; border-radius: 14px; background: linear-gradient(180deg, #0d1822, #0a131b); border: 1px solid var(--cizgi); }
.kasa-baslik { margin: 0 0 10px; font-family: 'Exo 2', sans-serif; font-size: 18px; color: var(--yesil); }
.kasa-izgara { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; }
.kasa-kutu { padding: 10px; border-radius: 10px; background: var(--panel2); border: 1px solid var(--cizgi); text-align: center; }
.kasa-kutu small { display: block; color: var(--soluk); font-size: 11px; margin-bottom: 4px; }
.kasa-kutu b { font-size: 17px; }
.kasa-art { color: var(--yesil); }
.kasa-eks { color: var(--kirmizi); }
.toast { position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%); z-index: 80; display: none; padding: 12px 20px; border-radius: 12px; background: #0f3a2a; border: 1px solid rgba(34,224,111,0.5); color: white; font-size: 14px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); }
.toast.acik { display: block; }
@media (max-width: 860px) { .toast { bottom: 96px; } }

/* kuponum */
.say { display: none; margin-left: auto; background: var(--yesil); color: #04110a; border-radius: 999px; font-size: 11px; font-weight: 800; padding: 1px 8px; }
.menu button { position: relative; }
.kp-liste { display: flex; flex-direction: column; gap: 10px; max-width: 720px; }
.kp-satir { display: flex; align-items: center; gap: 12px; background: var(--panel); border: 1px solid var(--cizgi); border-radius: 14px; padding: 12px 16px; }
.kp-satir .kp-mac { flex: 1; min-width: 0; font-weight: 600; }
.kp-satir .kp-mac small { display: block; color: var(--soluk); font-weight: 400; font-size: 12px; margin-top: 2px; }
.kp-pick { font-weight: 700; color: var(--yesil); white-space: nowrap; }
.kp-oran { background: var(--gri); border-radius: 6px; padding: 5px 10px; font-weight: 700; }
.kp-sil { width: 44px; height: 44px; border-radius: 10px; background: none; border: 1px solid var(--cizgi); color: var(--soluk); font-size: 20px; cursor: pointer; }
.kp-sil:hover { color: white; border-color: var(--kirmizi); }
.kp-toplam { max-width: 720px; margin-top: 16px; padding: 16px 20px; border-radius: 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px; background: linear-gradient(135deg, #0b2a1b, #0f3a2a); border: 1px solid rgba(34,224,111,.45); }
.kp-toplam b { font-size: 28px; color: var(--yesil); font-family: 'Exo 2', sans-serif; }
.kp-temizle { padding: 10px 16px; border-radius: 10px; background: none; border: 1px solid var(--cizgi); color: #cbd5df; cursor: pointer; font-family: inherit; min-height: 44px; }
.kp-bos { color: var(--soluk); padding: 20px 0; }
@media (max-width: 860px) { .say { position: absolute; top: 2px; right: 14%; margin: 0; } }

@media (max-width: 860px) {
  .uygulama { flex-direction: column; padding: 12px 12px 84px; gap: 12px; }
  .yan { position: fixed; z-index: 10; left: 10px; right: 10px; bottom: 10px; top: auto; height: auto; flex-direction: row; padding: 6px; border-radius: 18px; background: rgba(10,17,25,0.96); }
  .logo, .yan-alt { display: none; }
  .menu { flex-direction: row; width: 100%; justify-content: space-around; gap: 4px; }
  .menu button { flex-direction: column; gap: 3px; padding: 8px 4px; font-size: 11px; text-align: center; justify-content: center; }
  .ana { width: 100%; margin: 0; }
  .kartlar3 { grid-template-columns: 1fr; gap: 10px; }
  .kart3 { display: flex; align-items: center; gap: 14px; text-align: left; padding: 12px 16px; }
  .kart3 h2 { font-size: 20px; margin: 0; }
  .kart3 .sekil { margin: 0; width: 46px; height: 52px; flex: none; }
  .kart3 .altyazi { margin-top: 2px; font-size: 13px; color: #aab4be; }
  .ust-bar { flex-direction: column; align-items: stretch; }
  .ara { flex: none; }
  .guncelleme { text-align: left; }
}
@media (max-width: 480px) { .secim-kutu { grid-template-columns: 54px 48px 38px 18px; gap: 5px; } .kupon-izgara { grid-template-columns: 1fr; } }
</style>
</head>
<body data-v="maclar">
<div class="uygulama">
<nav class="yan">
<div class="logo"><img src="logo.png" alt="WinTips"><div class="logo-yazi"><span>Win<b>Tips</b></span><small>AI-POWERED SPORTS ANALYTICS</small></div></div>
<div class="menu">
<button class="aktif" data-v="maclar" onclick="goster('maclar')">@@I_MAC@@Maçlar</button>
<button data-v="kuponlar" onclick="goster('kuponlar')">@@I_KUP@@Hazır Kuponlar</button>
<button data-v="ligler" onclick="goster('ligler')">@@I_LIG@@Ligler</button>
<button data-v="performans" onclick="goster('performans')">@@I_PER@@Performans</button>
<button data-v="kuponum" onclick="goster('kuponum')">@@I_KPM@@Kuponlarım<span class="say" id="say">0</span></button>
</div>
<div class="yan-alt">Karadağ saati</div>
</nav>
<div class="ana-kap"><main class="ana">
<div class="ust-bar">
<div class="ara">@@I_ARA@@<input id="ara" type="search" placeholder="Takım, lig veya maç ara..." oninput="filtrele()"></div>
<div class="guncelleme">Son güncelleme: @@ZAMAN@@</div>
</div>
<div class="gun-seridi">@@GUNLER@@</div>
<div class="kartlar3">
<button class="kart3 k-mavi secili" data-v="maclar" onclick="goster('maclar')"><div class="sekil">@@I_MAC@@</div><div><h2>Fikstür</h2><span class="altyazi">Tüm Maçlar &amp; Tahminler</span></div></button>
<button class="kart3 k-mor" data-v="kuponlar" onclick="goster('kuponlar')"><div class="sekil">@@I_KUP@@</div><div><h2>Kuponlar</h2><span class="altyazi">Önerilen Yapay Zeka Kuponları</span></div></button>
<button class="kart3 k-yesil" data-v="ligler" onclick="goster('ligler')"><div class="sekil">@@I_LIG@@</div><div><h2>Puan Cetveli</h2><span class="altyazi">Lig Puan Durumu &amp; Form</span></div></button>
</div>

<section class="gorunum acik" id="v-maclar">
<div class="bolum-baslik"><h2><i class="nokta"></i>Yaklaşan Maçlar<span class="sayi" id="sayi">0</span></h2>
<select id="lig" onchange="filtrele()"><option>Tüm ligler</option>@@SECENEKLER@@</select></div>
<div class="filtre-bar">
<label>Güven <select id="f-guven" onchange="filtrele()"><option value="0">Hepsi</option><option value="55">%55 ve üstü</option><option value="65">%65 ve üstü</option><option value="75">%75 ve üstü</option></select></label>
<label>En iyi tahmin <select id="f-tahmin" onchange="filtrele()"><option value="">Hepsi</option><option>MS 1</option><option>MS X</option><option>MS 2</option><option>2,5 Üst</option><option>2,5 Alt</option><option>KG Var</option><option>KG Yok</option></select></label>
<label class="f-onay"><input type="checkbox" id="f-deger" onchange="filtrele()"> 💎 Sadece değerli</label>
<button type="button" class="f-temizle" id="f-temizle" onclick="filtreTemizle()" hidden>Temizle</button>
</div>
<div class="tablo-kap"><div class="tablo-ic">
@@KARTLAR@@
<div class="bos-mesaj" id="bos">Bu filtreye uygun maç yok.</div>
</div></div>
</section>

<section class="gorunum" id="v-kuponlar">
@@KUPONLAR@@
</section>

<section class="gorunum" id="v-ligler">
<div class="puan-kap">
<div class="puan-ust"><h2>Puan Durumu</h2>
<select id="puan-sec" onchange="puanSec()">@@PUANSEC@@</select></div>
@@PUANLAR@@
</div>
</section>

<section class="gorunum" id="v-performans">
@@PERFORMANS@@
</section>
<section class="gorunum" id="v-kuponum">
<div class="bolum-baslik"><h2>Kuponlarım</h2></div>
<div id="kuponum-liste"></div>
</section>
</main>
<aside class="sag" id="sag"></aside></div>
</div>
<div class="modal" id="modal" onclick="modalKapat(event)"><div class="modal-ic"><button class="modal-x" type="button" aria-label="Kapat" onclick="modalKapat()">×</button><div id="modal-icerik"></div></div></div>
<div hidden>@@SABLONLAR@@</div>
<div class="toast" id="toast"></div>
<script>
var gunDeger = "";
function goster(v) {
  document.body.dataset.v = v;
  var g = document.querySelectorAll(".gorunum");
  for (var i = 0; i < g.length; i++) g[i].classList.toggle("acik", g[i].id === "v-" + v);
  var m = document.querySelectorAll(".menu button, .kart3");
  for (var j = 0; j < m.length; j++) {
    var ayni = m[j].dataset.v === v;
    m[j].classList.toggle(m[j].classList.contains("kart3") ? "secili" : "aktif", ayni);
  }
  window.scrollTo({ top: 0, behavior: "smooth" });
}
function gunSec(el) {
  gunDeger = el.dataset.gun;
  var b = document.querySelectorAll(".gun");
  for (var i = 0; i < b.length; i++) b[i].classList.toggle("aktif", b[i] === el);
  goster("maclar");
  filtrele();
}
function puanSec() {
  var secim = document.getElementById("puan-sec").value;
  var t = document.querySelectorAll(".puan-lig");
  for (var j = 0; j < t.length; j++) t[j].style.display = t[j].dataset.lig === secim ? "" : "none";
}
function filtreTemizle() {
  document.getElementById("f-guven").value = "0";
  document.getElementById("f-tahmin").value = "";
  document.getElementById("f-deger").checked = false;
  filtrele();
}
function filtrele() {
  var lig = document.getElementById("lig").value;
  var ara = document.getElementById("ara").value.toLowerCase().trim();
  var minGuven = Number(document.getElementById("f-guven").value);
  var tahmin = document.getElementById("f-tahmin").value;
  var sadeceDeger = document.getElementById("f-deger").checked;
  var tm = document.getElementById("f-temizle");
  if (tm) tm.hidden = !(minGuven || tahmin || sadeceDeger);
  var satirlar = document.querySelectorAll(".satir");
  var gorunen = 0;
  for (var i = 0; i < satirlar.length; i++) {
    var s = satirlar[i];
    var basladi = Date.now() >= Number(s.dataset.bas);
    var goster_ = !basladi
      && (lig === "Tüm ligler" || s.dataset.lig === lig)
      && (gunDeger === "" || s.dataset.gun === gunDeger)
      && (ara === "" || s.dataset.ara.indexOf(ara) !== -1)
      && Number(s.dataset.guven) >= minGuven
      && (tahmin === "" || s.dataset.en === tahmin)
      && (!sadeceDeger || s.dataset.deger === "1");
    s.style.display = goster_ ? "" : "none";
    if (goster_) gorunen++;
  }
  document.getElementById("bos").style.display = gorunen ? "none" : "block";
  var sy = document.getElementById("sayi");
  if (sy) sy.textContent = gorunen;
}
var kupon = [];
try { kupon = JSON.parse(localStorage.getItem("wintips_kuponum2") || "[]"); } catch (e) { kupon = []; }
kupon = kupon.filter(function (k, i) { return !kupon.slice(i + 1).some(function (z) { return z.id === k.id; }); });
function kuponKaydet() { try { localStorage.setItem("wintips_kuponum2", JSON.stringify(kupon)); } catch (e) {} }
function kuponIndex(d) {
  return kupon.findIndex(function (k) { return k.id === d.id; });
}
function kupondaMi(d) {
  var i = kuponIndex(d);
  return i !== -1 && kupon[i].grup === d.grup && kupon[i].pick === d.pick;
}
function isaretle() {
  var b = document.querySelectorAll("#modal-icerik .odd-btn");
  for (var i = 0; i < b.length; i++) b[i].classList.toggle("kuponda", kupondaMi(b[i].dataset));
}
function kuponaEkleCikar(btn) {
  var d = btn.dataset;
  var i = kuponIndex(d);
  var eklendi = true;
  if (kupondaMi(d)) { kupon.splice(i, 1); eklendi = false; }
  else {
    var yeni = { id: d.id, grup: d.grup, pick: d.pick, oran: parseFloat(d.oran), ev: d.ev, dep: d.dep, evT: d.evtam, depT: d.deptam, bas: Number(d.bas), yuzde: parseFloat(d.yuzde), lig: d.lig };
    if (i !== -1) kupon[i] = yeni; else kupon.push(yeni);
  }
  kuponKaydet();
  kuponCiz();
  isaretle();
  return eklendi;
}
var SONUCLAR = @@SONUCLAR@@;
function secimSonucu(m) {
  var s = SONUCLAR[m.id];
  if (!s) return null;
  var e = s[0], d = s[1], t = e + d;
  var kurallar = { "MS 1": e > d, "MS X": e === d, "MS 2": e < d, "1,5 Üst": t >= 2, "1,5 Alt": t <= 1,
    "2,5 Üst": t >= 3, "2,5 Alt": t <= 2, "KG Var": e > 0 && d > 0, "KG Yok": e === 0 || d === 0 };
  return { tuttu: kurallar[m.pick], skor: e + "-" + d };
}
var kayitli = [];
try { kayitli = JSON.parse(localStorage.getItem("wintips_kayitli") || "[]"); } catch (e) { kayitli = []; }
function kayitliKaydet() { try { localStorage.setItem("wintips_kayitli", JSON.stringify(kayitli)); } catch (e) {} }
function saatYaz(ms) {
  return new Date(ms).toLocaleString("tr-TR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Podgorica" });
}
function bildir(m) {
  var t = document.getElementById("toast");
  t.textContent = m;
  t.classList.add("acik");
  setTimeout(function () { t.classList.remove("acik"); }, 2600);
}
function kuponCiz() {
  kupon = kupon.filter(function (k) { return Date.now() < k.bas; });
  var say = document.getElementById("say");
  say.textContent = kupon.length;
  say.style.display = kupon.length ? "inline-block" : "none";
  panelCiz(document.getElementById("sag"), false);
  kayitliCiz();
}
function kuponDurumu(k) {
  var s = k.maclar.map(secimSonucu);
  if (s.some(function (x) { return x && !x.tuttu; })) return "yatti";
  if (s.every(function (x) { return x; })) return "tuttu";
  return "bekliyor";
}
function paraYaz(x) {
  return x.toLocaleString("tr-TR", { maximumFractionDigits: 2 });
}
function kuponKari(k) {
  // Sonuçlanmış ve tutarı girilmiş kupon için net kâr/zarar. Aksi halde null.
  if (!(k.bahis > 0)) return null;
  var d = kuponDurumu(k);
  if (d === "tuttu") return k.bahis * (k.oran - 1);
  if (d === "yatti") return -k.bahis;
  return null;
}
function kasaOzeti() {
  var o = { net: 0, yatirilan: 0, bekleyen: 0, tuttu: 0, yatti: 0, tutarli: 0 };
  kayitli.forEach(function (k) {
    if (!(k.bahis > 0)) return;
    o.tutarli++;
    var d = kuponDurumu(k);
    if (d === "bekliyor") { o.bekleyen += k.bahis; return; }
    o.yatirilan += k.bahis;
    o.net += kuponKari(k);
    if (d === "tuttu") o.tuttu++; else o.yatti++;
  });
  o.roi = o.yatirilan > 0 ? (o.net / o.yatirilan) * 100 : null;
  return o;
}
function kasaKutusu() {
  var o = kasaOzeti();
  var kap = document.createElement("div"); kap.className = "kasa";
  var bas = document.createElement("h3"); bas.className = "kasa-baslik"; bas.textContent = "💰 Kasa";
  kap.appendChild(bas);
  if (!o.tutarli) {
    var p = document.createElement("p"); p.className = "kp-bos";
    p.textContent = "Kayıtlı kuponlara yatırdığın tutarı yaz. Kâr ve zarar burada görünür.";
    kap.appendChild(p); return kap;
  }
  var izg = document.createElement("div"); izg.className = "kasa-izgara";
  function kutu(etiket, deger, sinif) {
    var k = document.createElement("div"); k.className = "kasa-kutu";
    var e = document.createElement("small"); e.textContent = etiket;
    var d = document.createElement("b"); d.textContent = deger; if (sinif) d.className = sinif;
    k.appendChild(e); k.appendChild(d); izg.appendChild(k);
  }
  kutu("Net kâr / zarar", (o.net > 0 ? "+" : "") + paraYaz(o.net), o.net > 0 ? "kasa-art" : (o.net < 0 ? "kasa-eks" : ""));
  kutu("Getiri (ROI)", o.roi === null ? "-" : (o.roi > 0 ? "+" : "") + "%" + paraYaz(o.roi), o.roi > 0 ? "kasa-art" : (o.roi < 0 ? "kasa-eks" : ""));
  kutu("Sonuçlanan tutar", paraYaz(o.yatirilan));
  kutu("Bekleyen tutar", paraYaz(o.bekleyen));
  kutu("Tutan / Yatan", o.tuttu + " / " + o.yatti);
  kap.appendChild(izg);
  return kap;
}
var CANLI_LIG = @@CANLILIG@@;
var CANLI = {};
var canliMesgul = false;
function adBelirteci(s) {
  var at = ["fc", "cf", "afc", "ac", "as", "ssc", "sc", "fk", "sk", "the", "club", "de", "calcio", "1"];
  return (s || "").toLowerCase().normalize("NFD").replace(/[\\u0300-\\u036f]/g, "").replace(/[^a-z0-9 ]/g, " ")
    .split(/\\s+/).filter(function (t) { return t && at.indexOf(t) === -1; });
}
function adEsles(a, b) {
  // Kısa olan adın tüm kelimeleri uzun olanda varsa eşleşir ("Man City" ~ "Manchester City")
  var x = adBelirteci(a), y = adBelirteci(b);
  if (!x.length || !y.length) return false;
  var k = x.length <= y.length ? x : y, u = x.length <= y.length ? y : x;
  return k.every(function (t) {
    return u.some(function (v) { return v === t || (t.length >= 3 && v.indexOf(t) === 0) || (v.length >= 3 && t.indexOf(v) === 0); });
  });
}
function kuralTut(pick, e, d) {
  var t = e + d;
  var kur = { "MS 1": e > d, "MS X": e === d, "MS 2": e < d, "1,5 Üst": t >= 2, "1,5 Alt": t <= 1,
    "2,5 Üst": t >= 3, "2,5 Alt": t <= 2, "KG Var": e > 0 && d > 0, "KG Yok": e === 0 || d === 0 };
  return !!kur[pick];
}
function canliAdaylar() {
  var l = [], simdi = Date.now();
  kayitli.forEach(function (k) {
    k.maclar.forEach(function (m) {
      if (SONUCLAR[m.id] || !CANLI_LIG[m.lig]) return;
      if (simdi < m.bas - 5 * 60000 || simdi > m.bas + 5 * 3600000) return;
      l.push(m);
    });
  });
  return l;
}
function canliOlayBul(olaylar, m) {
  for (var i = 0; i < olaylar.length; i++) {
    try {
      var o = olaylar[i], rek = o.competitions[0].competitors;
      var ev = rek.filter(function (c) { return c.homeAway === "home"; })[0];
      var dep = rek.filter(function (c) { return c.homeAway === "away"; })[0];
      if (!ev || !dep) continue;
      var evOk = adEsles(m.evT || m.ev, ev.team.displayName) || adEsles(m.ev, ev.team.displayName);
      var depOk = adEsles(m.depT || m.dep, dep.team.displayName) || adEsles(m.dep, dep.team.displayName);
      if (!evOk || !depOk) continue;
      var st = o.competitions[0].status || o.status;
      return { durum: st.type.state, dakika: st.displayClock || "", e: parseInt(ev.score, 10) || 0, d: parseInt(dep.score, 10) || 0 };
    } catch (x) {}
  }
  return null;
}
function canliGuncelle() {
  if (!window.fetch || canliMesgul) return;
  var ad = canliAdaylar();
  if (!ad.length) return;
  var ligler = {};
  ad.forEach(function (m) { ligler[CANLI_LIG[m.lig]] = 1; });
  function t(d) { return d.getUTCFullYear() + ("0" + (d.getUTCMonth() + 1)).slice(-2) + ("0" + d.getUTCDate()).slice(-2); }
  var aralik = t(new Date(Date.now() - 86400000)) + "-" + t(new Date());
  canliMesgul = true;
  var isler = Object.keys(ligler).map(function (slug) {
    return fetch("https://site.api.espn.com/apis/site/v2/sports/soccer/" + slug + "/scoreboard?dates=" + aralik)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { return { slug: slug, olaylar: j && j.events ? j.events : [] }; })
      .catch(function () { return { slug: slug, olaylar: [] }; });
  });
  Promise.all(isler).then(function (sonuc) {
    var harita = {};
    sonuc.forEach(function (s) { harita[s.slug] = s.olaylar; });
    ad.forEach(function (m) {
      var o = canliOlayBul(harita[CANLI_LIG[m.lig]] || [], m);
      if (o) CANLI[m.id] = o;
    });
    canliMesgul = false;
    canliYaz();
  }, function () { canliMesgul = false; });
}
function canliYaz() {
  var alan = document.getElementById("kuponum-liste");
  if (!alan) return;
  var satirlar = alan.querySelectorAll(".kayit-mac");
  for (var i = 0; i < satirlar.length; i++) {
    var r = satirlar[i], k = kayitli[Number(r.dataset.k)];
    var el = r.querySelector(".canli-mac");
    if (!k || !el) continue;
    var m = k.maclar[Number(r.dataset.i)], c = CANLI[m.id];
    if (!c || SONUCLAR[m.id] || c.durum === "pre") { el.hidden = true; el.textContent = ""; continue; }
    var tut = kuralTut(m.pick, c.e, c.d);
    el.hidden = false;
    if (c.durum === "in") {
      el.className = "canli-mac canli";
      el.textContent = "🔴 CANLI " + c.dakika + " · " + c.e + "-" + c.d + " · " + (tut ? "şu an tutuyor ✅" : "şu an tutmuyor ❌");
    } else {
      el.className = "canli-mac";
      el.textContent = "Bitti " + c.e + "-" + c.d + (tut ? " ✅" : " ❌") + " · kesin sonuç sonra güncellenir";
    }
  }
  var kartlar = alan.querySelectorAll(".kayit-canli");
  for (var j = 0; j < kartlar.length; j++) {
    var kk = kayitli[Number(kartlar[j].dataset.k)];
    if (!kk) continue;
    var canli = 0, tutan = 0, tutmayan = 0;
    kk.maclar.forEach(function (m2) {
      var s = secimSonucu(m2);
      if (s) { if (s.tuttu) tutan++; else tutmayan++; return; }
      var c2 = CANLI[m2.id];
      if (!c2 || c2.durum === "pre") return;
      if (c2.durum === "in") canli++;
      if (kuralTut(m2.pick, c2.e, c2.d)) tutan++; else tutmayan++;
    });
    kartlar[j].hidden = canli === 0;
    kartlar[j].textContent = "🔴 " + canli + " maç canlı · şu an " + tutan + " tutuyor, " + tutmayan + " tutmuyor";
  }
}
function kayitliCiz() {
  var alan = document.getElementById("kuponum-liste");
  alan.textContent = "";
  var h = document.createElement("div"); h.className = "kp-hazir";
  panelCiz(h, true);
  if (h.childNodes.length) alan.appendChild(h);
  var b = document.createElement("h3"); b.className = "kp-alt-baslik";
  b.textContent = "Kayıtlı Kuponlar (" + kayitli.length + ")";
  alan.appendChild(b);
  if (!kayitli.length) {
    var p = document.createElement("p"); p.className = "kp-bos";
    p.textContent = "Henüz kayıtlı kupon yok. Maçlara tıklayıp tahmin ekle, sonra Kaydet düğmesine bas.";
    alan.appendChild(p); return;
  }
  alan.appendChild(kasaKutusu());
  var izgara = document.createElement("div"); izgara.className = "kayit-izgara";
  kayitli.forEach(function (k, ki) {
    var kart = document.createElement("div"); kart.className = "kayit";
    var ust = document.createElement("div"); ust.className = "kayit-ust";
    var tar = document.createElement("span"); tar.textContent = "Kaydedildi: " + saatYaz(k.t);
    var sil = document.createElement("button"); sil.type = "button"; sil.className = "kp-sil"; sil.textContent = "×";
    sil.setAttribute("aria-label", "Kayıtlı kuponu sil");
    sil.onclick = function () { kayitli = kayitli.filter(function (z) { return z !== k; }); kayitliKaydet(); kayitliCiz(); };
    var sonuclar = k.maclar.map(secimSonucu);
    var durum = document.createElement("span"); durum.className = "kayit-durum";
    if (sonuclar.some(function (x) { return x && !x.tuttu; })) { durum.textContent = "❌ Yattı"; durum.className += " yatti"; }
    else if (sonuclar.every(function (x) { return x; })) { durum.textContent = "✅ Tuttu"; durum.className += " tuttu"; }
    else durum.textContent = "⏳ Bekliyor";
    ust.appendChild(tar); ust.appendChild(durum); ust.appendChild(sil); kart.appendChild(ust);
    var cs = document.createElement("div"); cs.className = "kayit-canli"; cs.dataset.k = ki; cs.hidden = true;
    kart.appendChild(cs);
    k.maclar.forEach(function (m, mi) {
      var r = document.createElement("div"); r.className = "kayit-mac"; r.dataset.k = ki; r.dataset.i = mi;
      var ad = document.createElement("b"); ad.textContent = m.ev + " - " + m.dep;
      var pk = document.createElement("span"); pk.className = "p"; pk.textContent = m.pick + " @ " + m.oran.toFixed(2);
      var al = document.createElement("small"); al.textContent = saatYaz(m.bas) + (m.lig ? " · " + m.lig : "");
      var so = secimSonucu(m);
      if (so) al.textContent += " · Skor " + so.skor + (so.tuttu ? " ✅" : " ❌");
      var cm = document.createElement("small"); cm.className = "canli-mac"; cm.hidden = true;
      r.appendChild(ad); r.appendChild(pk); r.appendChild(al); r.appendChild(cm); kart.appendChild(r);
    });
    var alt = document.createElement("div"); alt.className = "kayit-alt";
    var o = document.createElement("span"); o.textContent = "Toplam oran ";
    var ob = document.createElement("b"); ob.textContent = k.oran.toFixed(2); o.appendChild(ob);
    var ih = document.createElement("span"); ih.textContent = "Tutma ihtimali ";
    var ib = document.createElement("b"); ib.textContent = k.ihtimal === null || k.ihtimal === undefined ? "-" : "%" + k.ihtimal; ih.appendChild(ib);
    alt.appendChild(o); alt.appendChild(ih); kart.appendChild(alt);
    var bh = document.createElement("div"); bh.className = "kayit-bahis";
    var bet = document.createElement("label"); bet.textContent = "Yatırılan tutar ";
    var gir = document.createElement("input"); gir.type = "number"; gir.min = "0"; gir.step = "any"; gir.inputMode = "decimal";
    gir.placeholder = "0"; gir.value = k.bahis > 0 ? k.bahis : "";
    gir.setAttribute("aria-label", "Kupona yatırılan tutar");
    gir.onchange = function () {
      var v = parseFloat(gir.value);
      if (v > 0) k.bahis = v; else delete k.bahis;
      kayitliKaydet(); kayitliCiz();
    };
    bet.appendChild(gir); bh.appendChild(bet);
    var kar = kuponKari(k);
    var ky = document.createElement("b"); ky.className = "kayit-kar";
    if (kar !== null) { ky.textContent = (kar > 0 ? "+" : "") + paraYaz(kar); ky.className += kar > 0 ? " kasa-art" : " kasa-eks"; }
    else if (k.bahis > 0) ky.textContent = "Sonuç bekleniyor";
    bh.appendChild(ky); kart.appendChild(bh);
    izgara.appendChild(kart);
  });
  alan.appendChild(izgara);
  canliYaz();
}
function kuponuKaydet() {
  if (!kupon.length) return;
  var toplam = 1, ihtimal = 1, tamam = true;
  kupon.forEach(function (k) {
    toplam *= k.oran;
    if (typeof k.yuzde === "number" && !isNaN(k.yuzde)) ihtimal *= k.yuzde / 100; else tamam = false;
  });
  kayitli.unshift({ t: Date.now(), maclar: kupon.slice(), oran: toplam, ihtimal: tamam ? Math.round(ihtimal * 100) : null });
  kayitliKaydet();
  kupon = [];
  kuponKaydet();
  kuponCiz();
  isaretle();
  bildir("Kupon kaydedildi. Kuponlarım sekmesinde.");
}
function panelCiz(p, gizleBos) {
  if (!p) return;
  p.textContent = "";
  if (!kupon.length && gizleBos) return;
  var ust = document.createElement("div"); ust.className = "sag-ust";
  var bas = document.createElement("span"); bas.textContent = "Kuponum (" + kupon.length + " Maç)";
  ust.appendChild(bas);
  if (kupon.length) {
    var x = document.createElement("button"); x.type = "button"; x.className = "sag-x"; x.textContent = "×";
    x.setAttribute("aria-label", "Kuponu temizle");
    x.onclick = function () { kupon = []; kuponKaydet(); kuponCiz(); isaretle(); };
    ust.appendChild(x);
  }
  p.appendChild(ust);
  if (!kupon.length) {
    var bos = document.createElement("p"); bos.className = "kp-bos";
    bos.textContent = "Kuponun boş. Bir maça tıklayıp tahmin ekle.";
    p.appendChild(bos); return;
  }
  var toplam = 1, ihtimal = 1, tamam = true;
  kupon.forEach(function (k) {
    toplam *= k.oran;
    if (typeof k.yuzde === "number" && !isNaN(k.yuzde)) ihtimal *= k.yuzde / 100; else tamam = false;
    var kart = document.createElement("div"); kart.className = "sg-kart";
    var ad = document.createElement("b"); ad.textContent = k.ev + " - " + k.dep;
    var yz = document.createElement("span"); yz.className = "sg-yuzde";
    yz.textContent = (typeof k.yuzde === "number" && !isNaN(k.yuzde)) ? "%" + k.yuzde : "";
    var alt = document.createElement("small"); alt.textContent = k.pick + " @ " + k.oran.toFixed(2) + (k.lig ? " · " + k.lig : "");
    var sil = document.createElement("button"); sil.type = "button"; sil.className = "sg-sil"; sil.textContent = "×";
    sil.setAttribute("aria-label", "Kuponumdan çıkar");
    sil.onclick = function () { kupon = kupon.filter(function (z) { return z !== k; }); kuponKaydet(); kuponCiz(); isaretle(); };
    kart.appendChild(ad); kart.appendChild(yz); kart.appendChild(alt); kart.appendChild(sil);
    p.appendChild(kart);
  });
  var altKap = document.createElement("div"); altKap.className = "sg-alt";
  function satir(etiket, deger, ekstra) {
    var r = document.createElement("div"); r.className = "sg-sat";
    var e = document.createElement("span"); e.textContent = etiket;
    var d = document.createElement("b"); d.textContent = deger; if (ekstra) d.className = ekstra;
    r.appendChild(e); r.appendChild(d); altKap.appendChild(r);
  }
  satir("Toplam Oran", toplam.toFixed(2));
  satir("Tutma İhtimali", tamam ? "%" + Math.round(ihtimal * 100) : "-", "yesil-y");
  var btn = document.createElement("button"); btn.type = "button"; btn.className = "sg-paylas"; btn.textContent = "Kaydet";
  btn.onclick = function () { kuponuKaydet(); };
  altKap.appendChild(btn);
  p.appendChild(altKap);
}
function kartAc(id) {
  var tpl = document.getElementById("kt-" + id);
  if (!tpl) return;
  var ic = document.getElementById("modal-icerik");
  ic.textContent = "";
  ic.appendChild(tpl.content.cloneNode(true));
  isaretle();
  document.getElementById("modal").classList.add("acik");
  document.body.classList.add("kilit");
}
function modalKapat(e) {
  if (e && e.target !== document.getElementById("modal")) return;
  document.getElementById("modal").classList.remove("acik");
  document.body.classList.remove("kilit");
}
document.addEventListener("click", function (e) {
  var o = e.target.closest(".odd-btn");
  if (o) {
    kuponaEkleCikar(o);
    return;
  }
  var s = e.target.closest(".satir");
  if (s) kartAc(s.dataset.id);
});
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape") modalKapat();
  if (e.key === "Enter" && document.activeElement && document.activeElement.classList.contains("satir")) kartAc(document.activeElement.dataset.id);
});
document.addEventListener("mousemove", function (e) {
  var c = e.target.closest && e.target.closest(".hero-match-card");
  if (c) {
    var r = c.getBoundingClientRect();
    c.style.setProperty("--mx", (e.clientX - r.left) + "px");
    c.style.setProperty("--my", (e.clientY - r.top) + "px");
  }
});
kuponCiz();
puanSec();
filtrele();
canliGuncelle();
setInterval(function () { if (!document.hidden) canliGuncelle(); }, 60000);
document.addEventListener("visibilitychange", function () { if (!document.hidden) canliGuncelle(); });
setInterval(filtrele, 60000);
</script>
</body>
</html>"""

IKONLAR = {
    "@@I_MAC@@": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7l4 3-1.5 5h-5L8 10z"/><path d="M12 7V3M16 10l4-1M14.5 15l2 4M9.5 15l-2 4M8 10L4 9"/></svg>',
    "@@I_KUP@@": '<svg viewBox="0 0 24 24"><path d="M3 7h18v3a2 2 0 0 0 0 4v3H3v-3a2 2 0 0 0 0-4z"/><path d="M14 7v10" stroke-dasharray="2 2"/></svg>',
    "@@I_LIG@@": '<svg viewBox="0 0 24 24"><path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5v2a3 3 0 0 0 3 3M16 6h3v2a3 3 0 0 1-3 3M12 13v4M9 20h6"/></svg>',
    "@@I_PER@@": '<svg viewBox="0 0 24 24"><path d="M4 19V5M4 19h16M8 15l3-4 3 2 5-6"/></svg>',
    "@@I_KPM@@": '<svg viewBox="0 0 24 24"><path d="M9 4h6v3H9zM7 5.5H5V20h14V5.5h-2M9 12h6M9 16h4"/></svg>',
    "@@I_ARA@@": '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg>',
}

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
zaman = datetime.now(KARADAG).strftime("%d.%m.%Y %H:%M")
bugun_tarih = datetime.now(KARADAG).date()
gun_dugmeleri = "<button class='gun aktif' data-gun='' onclick='gunSec(this)'>Tümü</button>"
for i in range(7):
    d = bugun_tarih + timedelta(days=i)
    etiket = "Bugün" if i == 0 else f"{d.day} {AYLAR[d.month - 1]}"
    gun_dugmeleri += f"<button class='gun' data-gun='{d.isoformat()}' onclick='gunSec(this)'>{etiket}</button>"
bos_kupon = "<p class='kupon-not'>Henüz kupon yok.</p>"
puan_sec = puan_secenekler.replace("<option>", "<option>")
sablonlar = "".join(f"<template id='kt-{m['id']}'>{detay_kart(m)}</template>" for m in tum)
sayfa = SABLON
for anahtar, deger in IKONLAR.items():
    sayfa = sayfa.replace(anahtar, deger)
sayfa = (sayfa.replace("@@ZAMAN@@", zaman).replace("@@GUNLER@@", gun_dugmeleri).replace("@@SECENEKLER@@", secenekler)
         .replace("@@KUPONLAR@@", kuponlar_html or bos_kupon).replace("@@PERFORMANS@@", PERF or bos_kupon)
         .replace("@@PUANSEC@@", puan_secenekler).replace("@@PUANLAR@@", puan_icerik).replace("@@KARTLAR@@", kartlar).replace("@@SABLONLAR@@", sablonlar))
sayfa = sayfa.replace("@@SONUCLAR@@", json.dumps(SONUCLAR)).replace("@@CANLILIG@@", json.dumps(CANLI_LIG, ensure_ascii=False))

with open("tahmin.html", "w", encoding="utf-8") as f:
    f.write(sayfa)
print("tahmin.html hazır")
