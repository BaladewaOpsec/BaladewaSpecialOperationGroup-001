import csv, datetime, functools, os, re, smtplib, time
from email.message import EmailMessage
from urllib.parse import quote_plus, urljoin, urlparse

import pandas as pd
import requests
import streamlit as st
from concurrent.futures import ThreadPoolExecutor
import whois
from bs4 import BeautifulSoup
from ddgs import DDGS
from deep_translator import GoogleTranslator

LOG = "terkirim.csv"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
LOWONGAN = ("lowongan", "loker", "vacancy", "vacancies", "hiring", "we are recruiting")
HR = ("hr", "recruit", "career", "karir", "crewing", "lamaran", "job")
LEWATI = ("noreply", "no-reply", "example", "sentry", ".png", ".jpg", ".webp")


CATATAN = []


def catat(teks):
    CATATAN.append(f"{datetime.datetime.now():%H:%M:%S} {teks}")


def ambil(url):
    try:
        r = requests.get(url, timeout=(4, 6), headers={"User-Agent": "Mozilla/5.0"})
        if r.ok and "text/html" in r.headers.get("content-type", ""):
            return BeautifulSoup(r.text[:1_000_000], "html.parser")
        catat(f"  dilewati (HTTP {r.status_code}, bukan halaman HTML/ditolak): {url}")
    except requests.RequestException as e:
        catat(f"  gagal dibuka ({type(e).__name__}): {url}")
    return None


KAMUS = {
    "pelayaran": "bulk carrier shipping company, dry bulk ship management, "
                 "ship manning crewing agency, shipping company, cruise line",
}


def pecah(teks):
    return [x.strip() for x in teks.split(",") if x.strip()]


def ke_inggris(bidang):
    hasil = []
    for kunci in pecah(bidang.lower()):
        if kunci in KAMUS:
            hasil.append(KAMUS[kunci])
            continue
        try:
            hasil.append(GoogleTranslator(source="id", target="en").translate(kunci) + " company")
        except Exception:
            hasil.append(kunci)
    return ", ".join(hasil)


REGION = {
    "Local": "Indonesia",
    "Asian": "Asia Singapore Malaysia Philippines",
    "Middle East": "Middle East Dubai UAE Qatar Saudi",
    "Worldwide": "worldwide international",
}
MATA_UANG = r"(?:USD|US\$|IDR|Rp\.?|SGD|AED|SAR|QAR|MYR|EUR|GBP|\$|€|£)"
ANGKA = r"\d[\d.,]*(?:\s?(?:juta|jt|k\b))?"
GAJI_RE = re.compile(
    rf"(?:{MATA_UANG}\s?{ANGKA}(?:\s?(?:-|–|to|s/d)\s?(?:{MATA_UANG}\s?)?{ANGKA})?"
    rf"|{ANGKA}\s?(?:USD|IDR|SGD|AED|SAR)\b)", re.I)
SERTIFIKAT = re.compile(
    r"\b(BNSP|AK3|SIM [ABC]|BST|SCRB|AFF|MFA|SAT|SDSD|STCW|COC|COP|BRM|ERM|ECDIS|ANT[- ](?:I{1,3}|IV|V)|"
    r"ATT[- ](?:I{1,3}|IV|V)|TOEFL|IELTS|[Ss]eaman'?s? [Bb]ook|[Bb]uku [Pp]elaut|"
    r"[Pp]assport|[Pp]aspor|[Mm]edical [Cc]ertificate|[Ss]ertifikat [A-Z]\w+)\b")
SYARAT_RE = re.compile(r"(requirements?|qualifications?|persyaratan|kualifikasi)\s*:?", re.I)
NOMOR_RE = re.compile(r"(?<![\w.,])(?:\+\d|\(0|0|62)[\d\s().-]{6,16}\d")


def cari_gaji(teks):
    hasil = []
    for m in GAJI_RE.finditer(teks):
        sekitar = teks[max(0, m.start() - 80):m.end() + 40].lower()
        if re.search(r"salary|gaji|wage|upah|per month|/ ?month|per bulan|/ ?bulan", sekitar):
            hasil.append(m.group().strip(" .,"))
    return ", ".join(dict.fromkeys(hasil[:3])) or "unknown"


def rapikan(nomor):
    n = re.sub(r"\D", "", nomor)
    return "62" + n[1:] if n.startswith("0") else n


def cari_nomor(teks, links):
    wa, telp = [], []
    for link in links:
        m = re.search(r"(?:wa\.me/|whatsapp\.com/send/?\?phone=)\+?(\d{9,15})", link)
        if m:
            wa.append(m.group(1))
        if link.startswith("tel:"):
            telp.append(rapikan(link))
    for m in NOMOR_RE.finditer(teks):
        n = rapikan(m.group())
        if not 9 <= len(n) <= 15:
            continue
        sebelum = teks[max(0, m.start() - 40):m.start()].lower()
        kata = re.findall(r"whats ?app|\bwa\b|telp|telepon|phone|\btel\b|\bhp\b|contact|hubungi|call", sebelum)
        if kata:  # pakai label yang paling dekat dengan nomor
            (wa if kata[-1].startswith("w") else telp).append(n)
    return (wa[0] if wa else ""), (telp[0] if telp else "")


GAGAL = {}


def cari_web(q, wilayah, jumlah):
    pendek = " ".join(q.split()[:4]) + " recruitment email"
    for kueri in (q, pendek):
        for mesin in ("yahoo", "brave", "mojeek", "startpage"):
            if GAGAL.get(mesin, 0) >= 4:
                continue
            try:
                hasil = list(DDGS().text(kueri, region=wilayah, max_results=jumlah, backend=mesin))
                catat(f"{mesin}: {len(hasil)} hasil untuk '{kueri}'")
                if hasil:
                    GAGAL[mesin] = 0
                    return hasil
                GAGAL[mesin] = GAGAL.get(mesin, 0) + 1
            except Exception as e:
                GAGAL[mesin] = GAGAL.get(mesin, 0) + 1
                catat(f"{mesin}: {type(e).__name__}: {e} | '{kueri}'")
            time.sleep(0.5)
    return []


NEGARA = {
    "Indonesia": r"indonesia|jakarta|surabaya|semarang|batam|\.id\b|\+62",
    "Singapore": r"singapore|\+65", "Malaysia": r"malaysia|kuala lumpur|\+60",
    "Philippines": r"philippines|manila|\+63", "India": r"\bindia\b|mumbai|\+91",
    "China": r"\bchina\b|shanghai|hong kong", "Japan": r"\bjapan\b|tokyo",
    "UAE": r"\buae\b|dubai|abu dhabi|\+971", "Qatar": r"qatar|doha",
    "Saudi Arabia": r"saudi|jeddah|dammam", "Greece": r"greece|piraeus",
    "Norway": r"norway|oslo", "UK": r"united kingdom|london", "USA": r"united states|\busa\b",
}
ASIA = {"Singapore", "Malaysia", "Philippines", "India", "China", "Japan"}
TIMTENG = {"UAE", "Qatar", "Saudi Arabia"}
GRATIS = {"gmail.com", "yahoo.com", "yahoo.co.id", "hotmail.com", "outlook.com"}


def cari_lokasi(teks, domain):
    isi = f"{teks} {domain}".lower()
    skor = {n: len(re.findall(pola, isi)) for n, pola in NEGARA.items()}
    if domain.endswith(".id"):
        skor["Indonesia"] += 5
    urut = [n for n in sorted(skor, key=skor.get, reverse=True) if skor[n]]
    if not urut:
        return "unknown", "unknown"
    utama = urut[0]
    wilayah = ("Local" if utama == "Indonesia" else "Asian" if utama in ASIA
               else "Middle East" if utama in TIMTENG else "Worldwide")
    return wilayah, ", ".join(urut[:3])


def cari_izin(teks):
    pola = r"\b(SIUPPAK|SIUKAK|SIP3MI)\b([^A-Za-z]{0,6}(?:(?:No|Nomor)\b\.?)?[\s:]*[\d][\w./-]{0,30})?"
    izin = dict.fromkeys((a + b).strip() for a, b in re.findall(pola, teks))
    lain = dict.fromkeys(re.findall(r"\b(ISO ?9001|ISO ?45001|MLC[ ,]*2006)\b", teks))
    return ", ".join(list(izin)[:3] + list(lain)) or "unknown"


@functools.lru_cache(maxsize=500)
def umur_domain(domain):
    try:
        dibuat = whois.whois(domain).creation_date
        if isinstance(dibuat, list):
            dibuat = dibuat[0]
        return (datetime.datetime.now() - dibuat.replace(tzinfo=None)).days
    except Exception as e:
        if type(e).__name__ == "WhoisDomainNotFoundError":
            return -1
        catat(f"  whois {domain} tidak terbaca ({type(e).__name__})")
        return None


def cek_risiko(teks, email, domain_web, wilayah, izin):
    tanda, berat = [], False
    domain_email = email.split("@")[-1] if email else ""
    domain = domain_email if domain_email and domain_email not in GRATIS else domain_web
    hari = umur_domain(domain)
    if re.search(r"biaya (administrasi|penempatan|pendaftaran|proses)|placement fee|"
                 r"processing fee|registration fee", teks, re.I):
        tanda.append("menyebut biaya (baca konteksnya)")
        berat = True
    if domain_email in GRATIS:
        tanda.append("email gratisan")
    elif domain_email and not domain_web.endswith(domain_email):
        tanda.append("domain email beda dengan web")
    if hari is None:
        tanda.append("umur web tidak diketahui")
    elif hari < 0:
        tanda.append("domain tidak ditemukan di whois (cek manual)")
        berat = True
    elif hari < 365:
        tanda.append("domain baru (<1 tahun)")
        berat = True
    if izin != "-" and not re.search("SIUPPAK|SIUKAK|SIP3MI", izin):
        tanda.append("izin keagenan awak kapal tidak tercantum")
    level = "TINGGI" if berat else "PERLU DICEK" if tanda else "tidak ada tanda"
    umur = "unknown" if hari is None or hari < 0 else f"{hari / 365:.1f} tahun"
    return level, "; ".join(tanda) or "-", umur, domain


MARITIM = r"pelayaran|kapal|maritim|shipping|cruise|crew|marine|offshore|vessel"


def proses(item, daftar_posisi, maritim):
    url, hasil, dikunjungi = item["href"], {}, set()
    soup = ambil(url)
    if soup is None:
        return hasil
    halaman = [soup]
    for a in soup.find_all("a", href=True):
        link = urljoin(url, a["href"])
        if (len(halaman) < 3 and link not in dikunjungi
                and urlparse(link).netloc == urlparse(url).netloc
                and re.search("contact|kontak|career|karir", link, re.I)):
            dikunjungi.add(link)
            h = ambil(link)
            if h:
                halaman.append(h)
    teks = " ".join(h.get_text(" ", strip=True) for h in halaman)
    hrefs = [a["href"] for h in halaman for a in h.find_all("a", href=True)]
    kecil = teks.lower()
    loker = any(k in kecil for k in LOWONGAN)
    wa, telp = cari_nomor(teks, hrefs)
    cocok = [p for p in daftar_posisi if p and p.lower() in kecil]
    syarat = SYARAT_RE.search(teks)
    mailto = " ".join(h for h in hrefs if h.startswith("mailto:"))
    emails = {e.lower().strip(".") for e in EMAIL_RE.findall(teks + " " + mailto)}
    emails = [e for e in emails if not any(x in e for x in LEWATI)]
    if not emails and wa and loker:
        emails = [""]
    for email in emails:
        kunci = email or wa
        if kunci in hasil:
            continue
        skor = (2 * loker + 3 * any(k in email.split("@")[0] for k in HR)
                + 2 * bool(cocok) + 4 * (maritim and "bulk" in kecil) + 2 * bool(wa))
        domain_web = urlparse(url).netloc.removeprefix("www.")
        wilayah, lokasi = cari_lokasi(teks, domain_web)
        izin = cari_izin(teks) if maritim and wilayah == "Local" else "-"
        level, alasan, umur, domain = cek_risiko(teks, email, domain_web, wilayah, izin)
        ulasan = quote_plus(f'"{domain}" penipuan OR scam OR review')
        hasil[kunci] = {
            "region": wilayah, "lokasi": lokasi, "izin": izin,
            "risiko": level, "alasan_risiko": alasan, "umur_domain": umur,
            "cek_ulasan": f"https://www.google.com/search?q={ulasan}",
            "kirim": False, "perusahaan": item["title"][:60], "email": email,
            "posisi": (cocok or daftar_posisi)[0],
            "whatsapp": f"https://wa.me/{wa}" if wa else "unknown",
            "telepon": telp or "unknown",
            "gaji": cari_gaji(teks),
            "sertifikasi": ", ".join(dict.fromkeys(SERTIFIKAT.findall(teks))) or "unknown",
            "syarat": teks[syarat.start():syarat.start() + 500] if syarat else "unknown",
            "kalimat_khusus": "", "ada_loker": loker, "skor": skor, "sumber": url,
        }
    return hasil


def cari(bidang, kata_en, posisi, region, jumlah):
    daftar_posisi = pecah(posisi) or [""]
    queries = [f"{k} {p} {REGION[region]} recruitment email whatsapp"
               for k in pecah(kata_en)[:4] for p in daftar_posisi[:3]]
    if region == "Local":
        queries = [f"lowongan {p} {b} kirim CV email WhatsApp"
                   for b in pecah(bidang)[:2] for p in daftar_posisi[:2]] + queries
    CATATAN.clear()
    GAGAL.clear()
    hasil, situs = {}, {}
    bar = st.progress(0.0, "Mencari...")
    for i, q in enumerate(queries):
        for item in cari_web(q, "id-id" if region == "Local" else "us-en", jumlah):
            if item["href"].startswith("http"):  # lewati link /go/ (iklan)
                situs.setdefault(item["href"], item)
        bar.progress((i + 1) / len(queries), "Mencari...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        semua = pool.map(lambda it: proses(it, daftar_posisi, bool(re.search(MARITIM, bidang, re.I))), situs.values())
        for n, baris in enumerate(semua, 1):
            for kunci, row in baris.items():
                hasil.setdefault(kunci, row)
            bar.progress(n / len(situs), f"Membaca halaman {n}/{len(situs)}...")
    bar.empty()
    return sorted(hasil.values(), key=lambda x: -x["skor"])


def sudah_dikirim(pengirim):
    if not os.path.exists(LOG):
        return set()
    with open(LOG, encoding="utf-8") as f:
        return {r[1] for r in csv.reader(f) if len(r) > 1 and (len(r) < 4 or r[3] == pengirim)}


def buat_email(tujuan, row, profil, cv):
    tambahan = f"{row['kalimat_khusus']}\n\n" if row["kalimat_khusus"] else ""
    isi = profil["template"].format(
        company=row["perusahaan"], position=row["posisi"], extra=tambahan,
        name=profil["nama"], phone=profil["telepon"])
    msg = EmailMessage()
    msg["From"] = profil["email"]
    msg["To"] = tujuan
    msg["Subject"] = f"Job Application - {row['posisi']} - {profil['nama']}"
    msg.set_content(isi)
    msg.add_attachment(cv.getvalue(), maintype="application",
                       subtype="pdf", filename=cv.name)
    return msg


def kirim(msg, profil):
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(profil["email"], profil["sandi"])
        s.send_message(msg)


TEMPLATE = """Dear Recruitment Team of {company},

I hope this email finds you well.

I am writing to formally express my interest in the {position} position at {company}. I would be grateful for the opportunity to be considered, whether for a current vacancy or for future openings.

I am eager to develop my career with a company such as yours. I am committed to working safely and responsibly, following company procedures and instructions, and learning continuously. I am also prepared to work as part of a diverse team and to adapt to the demands of the role.

{extra}Please find my Curriculum Vitae attached for your review. It contains the details of my education, certifications and experience. I would be pleased to provide any additional documents you may require.

I would welcome the opportunity to discuss my application in an interview at a time convenient to you. I can be reached by reply to this email or by phone at {phone}.

Thank you very much for your time and consideration. I look forward to hearing from you.

Yours faithfully,

{name}
{phone}
"""

st.set_page_config(page_title="Kirim CV", layout="wide")
st.title("Kirim CV")

with st.sidebar:
    st.header("Data kamu")
    profil = {
        "nama": st.text_input("Nama lengkap"),
        "telepon": st.text_input("Nomor HP"),
        "email": st.text_input("Alamat Gmail"),
        "sandi": st.text_input("App Password Gmail", type="password").replace(" ", ""),
    }
    cv = st.file_uploader("CV bahasa Inggris (PDF)", type="pdf")

tab1, tab2, tab3 = st.tabs(["1. Cari perusahaan", "2. Isi email", "3. Periksa dan kirim"])

with tab1:
    bidang = st.text_input("Bidang pekerjaan", "pelayaran")
    posisi = st.text_input("Posisi yang dilamar", "Deck Cadet")
    kata_en = st.text_input(
        "Kata kunci Inggris (otomatis, boleh diedit; pisahkan dengan koma)",
        ke_inggris(bidang))
    region = st.selectbox("Region", list(REGION), index=1)
    jumlah = st.slider("Hasil per pencarian", 5, 30, 10)
    if st.button("Cari email"):
        st.session_state.data = cari(bidang, kata_en, posisi, region, jumlah)
        st.session_state.catatan = "\n".join(CATATAN)
        if not st.session_state.data:
            st.info("Belum ada hasil. Coba region atau kata kunci lain.")

    if st.toggle("Mode debug") and st.session_state.get("catatan"):
        st.code(st.session_state.catatan, language=None)
        st.download_button("Unduh catatan debug", st.session_state.catatan, "debug.txt")

with tab2:
    profil["template"] = st.text_area(
        "Template (biarkan tulisan di dalam { } tetap ada)", TEMPLATE, height=360)

with tab3:
    if not st.session_state.get("data"):
        st.info("Cari perusahaan dulu di tab 1.")
    else:
        st.write("Perbaiki nama perusahaan, cek sumbernya, lalu centang yang mau dikirim.")
        if st.toggle("Tampilan HP"):
            baris = []
            for i, asli in enumerate(st.session_state.data):
                row, k = dict(asli), f"{i}_{asli['email']}_{asli['sumber']}"
                with st.container(border=True):
                    row["kirim"] = st.checkbox(row["email"] or "Tanpa email", key="c" + k,
                                               disabled=not row["email"])
                    row["perusahaan"] = st.text_input("Perusahaan", row["perusahaan"], key="p" + k)
                    row["posisi"] = st.text_input("Posisi", row["posisi"], key="q" + k)
                    st.text(f"Region: {row['region']} | Gaji: {row['gaji']}\n"
                            f"Risiko: {row['risiko']} ({row['alasan_risiko']})\n"
                            f"Sertifikasi: {row['sertifikasi']}\nIzin: {row['izin']}\n"
                            f"Telepon: {row['telepon']}")
                    if row["whatsapp"] != "unknown":
                        st.link_button("WhatsApp", row["whatsapp"])
                    st.link_button("Buka sumber", row["sumber"])
                    st.link_button("Cek ulasan", row["cek_ulasan"])
                    with st.expander("Syarat"):
                        st.text(row["syarat"])
                baris.append(row)
            df = pd.DataFrame(baris)
        else:
            df = st.data_editor(
                pd.DataFrame(st.session_state.data), hide_index=True,
                column_config={k: st.column_config.LinkColumn(k) for k in ("sumber", "whatsapp", "cek_ulasan")},
                disabled=["ada_loker", "skor", "sumber", "region", "lokasi", "izin",
                          "risiko", "alasan_risiko", "umur_domain", "cek_ulasan"])
        pilih = df[df["kirim"] & (df["email"] != "")].to_dict("records")
        lengkap = all([profil["nama"], profil["email"], profil["sandi"], cv])
        if not lengkap:
            st.warning("Lengkapi data dan CV di panel kiri.")
        try:
            if pilih and lengkap:
                contoh = buat_email(pilih[0]["email"], pilih[0], profil, cv)
                st.code(f"Subject: {contoh['Subject']}\n\n"
                        f"{contoh.get_body().get_content()}", language=None)
                if st.button("Kirim tes ke email saya"):
                    kirim(buat_email(profil["email"], pilih[0], profil, cv), profil)
                    st.success("Email tes terkirim.")
                if st.button(f"Kirim lamaran ({len(pilih)} dipilih, maksimal 20)"):
                    lama = sudah_dikirim(profil["email"])
                    for row in pilih[:20]:
                        if row["email"] in lama:
                            st.write(f"Dilewati, sudah pernah: {row['email']}")
                            continue
                        kirim(buat_email(row["email"], row, profil, cv), profil)
                        with open(LOG, "a", newline="", encoding="utf-8") as f:
                            csv.writer(f).writerow(
                                [datetime.datetime.now(), row["email"], row["perusahaan"], profil["email"]])
                        lama.add(row["email"])
                        st.write(f"Terkirim: {row['email']}")
                        time.sleep(45)  # jeda agar tidak dianggap spam
                    st.success("Selesai.")
        except Exception as e:
            st.error(f"Gagal: {e}")
