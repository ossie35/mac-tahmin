import math
import os
import requests
from datetime import datetime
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
KARADAG = ZoneInfo("Europe/Podgorica")

LIGLER = {
    "PL": "Premier Lig",
    "PD": "La Liga",
    "SA": "Serie A",
    "BL1": "Bundesliga",
    "FL1": "Ligue 1",
}


BAYRAK = {"PL": "gb-eng", "PD": "es", "SA": "it", "BL1": "de", "FL1": "fr"}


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


def lig_maclari(kod):
    adres = f"https://api.football-data.org/v4/competitions/{kod}/matches"
    veri = requests.get(adres, headers={"X-Auth-Token": ANAHTAR}).json()
    maclar = veri.get("matches", [])
    biten = [m for m in maclar if m["status"] == "FINISHED"]
    if not biten:
        print("Veri alınamadı:", kod, veri)
        return []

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
    gelecek = [m for m in maclar if m["status"] in ("TIMED", "SCHEDULED")][:10]
    for m in gelecek:
        ev = m["homeTeam"]["name"]
        dep = m["awayTeam"]["name"]
        if ev not in guc or dep not in guc:
            continue
        ev_xg = ort_ev * guc[ev][0] * guc[dep][1]
        dep_xg = ort_dep * guc[dep][0] * guc[ev][1]
        p1, px, p2, ust15, ust, kg = olasiliklar(ev_xg, dep_xg)
        sonuc.append({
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
    kart = f"<div class='kart' data-lig='{s['lig']}'>"
    kart += f"<div class='ust'><span class='lig'><img src='{bayrak}' alt=''>{s['lig']}</span><span class='yildiz' onclick='yildiz(this)'>☆</span></div>"
    kart += f"<div class='orta'>{takim_blogu(s['ev'])}<div class='saat'><span class='gun'>{gun}</span><b>{saat}</b><small>vs</small></div>{takim_blogu(s['dep'])}</div>"
    kart += sonuc_kutulari(s["a"], s["b"], s["c"])
    kart += market_kutulari([("1,5 ÜST", s["ust15"]), ("2,5 ÜST", s["ust"]), ("KG VAR", s["kg"])])
    kart += "</div>\n"
    return kart


tum = []
for kod in LIGLER:
    tum += lig_maclari(kod)
    print(LIGLER[kod], "tamam")
tum.sort(key=lambda s: s["zaman"])

kartlar = "".join(kart_yap(s) for s in tum)
secenekler = "".join(f"<option>{ad}</option>" for ad in LIGLER.values())

SABLON = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Maç Tahminleri</title>
<style>
body { margin: 0; font-family: 'Segoe UI', Arial, sans-serif; background: #eef1f5; color: #1f2937; }
header { padding: 40px 20px 30px; text-align: center; color: white; background: linear-gradient(135deg, #1b2a4a, #2b4a7a); }
header h1 { margin: 0 0 8px; font-size: 34px; }
header p { margin: 4px 0; color: #c9d6e8; }
.filtre { max-width: 1100px; margin: 24px auto 0; padding: 0 20px; }
select { font-size: 16px; padding: 8px 12px; background: white; color: #1f2937; border: 1px solid #cbd5e1; border-radius: 8px; }
.izgara { max-width: 1100px; margin: 20px auto 30px; padding: 0 20px; display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 18px; }
.kart { background: white; border-radius: 18px; padding: 18px; box-shadow: 0 2px 10px rgba(0,0,0,0.08); }
.ust { display: flex; justify-content: space-between; align-items: center; font-size: 15px; font-weight: 600; margin-bottom: 14px; }
.lig img { width: 24px; height: 16px; object-fit: cover; border-radius: 2px; vertical-align: middle; margin-right: 8px; }
.yildiz { cursor: pointer; font-size: 20px; color: #9ca3af; }
.yildiz:hover { color: #f5c542; }
.orta { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 14px; }
.takim { flex: 1; text-align: center; font-weight: bold; font-size: 17px; }
.takim img { width: 56px; height: 56px; object-fit: contain; display: block; margin: 0 auto 8px; }
.saat { text-align: center; white-space: nowrap; }
.saat .gun { display: block; font-size: 14px; color: #6b7280; margin-bottom: 2px; }
.saat b { font-size: 22px; }
.saat small { display: block; font-size: 15px; color: #9ca3af; margin-top: 6px; }
.sonuc, .marketler { display: flex; gap: 10px; }
.sonuc { margin-bottom: 4px; }
.marketler { margin-top: 14px; gap: 12px; }
.sutun { flex: 1; }
.etiket { text-align: center; color: #9ca3af; font-weight: 600; font-size: 14px; margin-bottom: 4px; }
.panel { background: #f3f4f6; border-radius: 12px; padding: 8px 6px 6px; }
.panel .etiket { font-size: 12px; color: #6b7280; margin-bottom: 6px; }
.kutu { text-align: center; color: white; font-weight: bold; border-radius: 10px; padding: 6px 0; font-size: 15px; }
.kutu.buyuk { padding: 10px 0; font-size: 18px; }
.cift { display: flex; gap: 4px; }
.cift .kutu { flex: 1; }
.yesil { background: #22b14c; }
.sari { background: #ffc90e; color: #1f2937; }
.kirmizi { background: #ed1c24; }
</style>
</head>
<body>
<header>
<h1>⚽ Maç Tahminleri</h1>
<p>Avrupa'nın 5 büyük ligi · yaklaşan maçlar · saatler Karadağ saatiyle</p>
<p>Son güncelleme: ZAMAN</p>
</header>
<div class="filtre">
<select id="lig" onchange="filtrele()">
<option>Tüm ligler</option>
SECENEKLER
</select>
</div>
<div class="izgara">
KARTLAR
</div>
<script>
function yildiz(el) {
  el.textContent = el.textContent === '☆' ? '★' : '☆';
}
function filtrele() {
  var secim = document.getElementById("lig").value;
  var kartlar = document.querySelectorAll(".kart");
  for (var i = 0; i < kartlar.length; i++) {
    var goster = secim === "Tüm ligler" || kartlar[i].dataset.lig === secim;
    kartlar[i].style.display = goster ? "" : "none";
  }
}
</script>
</body>
</html>"""

zaman = datetime.now(KARADAG).strftime("%d.%m.%Y %H:%M")
sayfa = SABLON.replace("ZAMAN", zaman).replace("SECENEKLER", secenekler).replace("KARTLAR", kartlar)

with open("tahmin.html", "w", encoding="utf-8") as f:
    f.write(sayfa)
print("tahmin.html hazır")