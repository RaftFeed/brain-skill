"""Bounded, offline Indonesian/English query expansion for automatic recall."""

import re

# One vote per concept regardless of how many variants match.
LEXICON = """
memory memori ingatan
retrieval retrieve retrieved recall pencarian penelusuran search lookup
evaluation evaluate evaluating eval evaluasi penilaian nilai menilai assess assessment measure mengukur ngetes menguji pengujian
quality kualitas mutu
context konteks
relevance relevant relevan relevansi
document documents dokumen
response responses answer answers jawaban respons keluaran output
language bahasa
model models
agent agents agen asisten assistants
testing test tests tes uji
trace traces log logs jejak
history riwayat histori
message messages pesan percakapan
score scores skor scoring
debug debugging menelusuri
coding pemrograman programming kode code pengodean
software perangkatlunak
issue issues masalah
benchmark benchmarks leaderboard tolokukur
compare comparison bandingkan membandingkan bandingin perbandingan
chart charts grafik diagram bagan plot
choose choosing selection selector pick pilih memilih pemilihan tentukan menentukan
suitable suits suit appropriate best tepat pas cocok sesuai
type types jenis tipe
data dataset datasets
structure shape struktur bentuk
visualization visualisation visualizations visualisasi visual
javascript js
line lines garis
dot dots titik
layer layers layered lapisan
library libraries pustaka
exploration exploratory eksplorasi
browser peramban
network jaringan jejaring
neural saraf
attention perhatian atensi
learning belajar pembelajaran
demo interactive interaktif
paper papers jurnal publikasi makalah publication publications artikel literature literatur
academic scholarly akademik ilmiah
api programmatic terprogram endpoint
research riset penelitian
citation citations sitasi kutipan rujukan
graph graf
related similar serupa terkait nyambung sejenis
discovery discover menemukan temukan
index indeks
query queries kueri
database databases basisdata
execution eksekusi
plan rencana
slow lambat
local lokal
usage use menggunakan dipakai penggunaan
forecast forecasting prediksi prediction predictions peramalan perkiraan
classification klasifikasi
clustering pengelompokan klasterisasi
sequence sequences urutan
series deret runtun
time waktu temporal
archive collection koleksi kumpulan arsip
reference references referensi acuan
strategy strategi strategies
backtest backtesting backtests
historical historis
trading perdagangan
bias biased leakage bocor kebocoran
signal signals sinyal
future mendatang masadepan
interface interfaces antarmuka ui
game games permainan gim
screen screens layar tampilan
video videos
inventory inventaris
component components widgets widget komponen elemen
catalog katalog gallery galeri
system systems sistem
design desain
typography tipografi font fonts huruf
scale skala rasio
size sizes sizing ukuran
responsive responsif fluid fleksibel
width lebar
viewport viewports
calculator calculate hitung menghitung
mobile hp ponsel
background backgrounds latar
vector vectors vektor svg
generate generator generative generatif membuat buat bikin maker
pattern patterns pola
texture textures tekstur
abstract abstrak
art seni
site website situs web webpage
page pages halaman
color colors colour colours warna
palette palettes palet kombinasi scheme skema
preview pratinjau simulasi
animation animations animasi motion
transition transitions transisi perpindahan
curve curves kurva
easing percepatan perlambatan
timing durasi
recipe recipes resep
cooking cook masak memasak masakan
chicken ayam
rice nasi
fried goreng
scroll scrolling gulir menggulir
landing beranda
shader shaders
poster posters
effect effects efek
record recording rekam merekam perekaman
development pengembangan
container containers kontainer
"""
GROUPS = {}
for line in LEXICON.strip().splitlines():
    group = tuple(line.split())
    for token in group:
        GROUPS[token] = group

# Directional associations help fetch candidates. They cannot independently
# satisfy the match threshold for a retrieved document.
RELATED = {
    "rag": ("retrieval", "memory", "dokumen", "context"),
    "memory": ("retrieval", "recall"),
    "retrieval": ("memory", "dokumen"),
    "context": ("retrieval", "rag"),
    "quality": ("evaluation", "validation"),
    "citation": ("graph", "jaringan", "paper"),
    "graph": ("network",),
    "metadata": ("api", "database"),
    "api": ("metadata",),
    "palette": ("color", "warna", "palet"),
    "chart": ("visualisasi", "grafik"),
    "vector": ("tekstur", "pola"),
    "background": ("tekstur", "svg"),
    "typography": ("skala", "responsive"),
    "animation": ("motion", "transisi"),
    "hud": ("game", "menu"),
    "inventory": ("menu", "game"),
    "benchmark": ("performa", "evaluasi"),
    "agent": ("model", "llm"),
    "attention": ("transformer", "neural"),
    "sql": ("sqlite", "query"),
    "query": ("indeks", "database"),
    "bias": ("lookahead", "validation"),
    "backtest": ("trading", "strategi"),
    "series": ("forecasting", "classification"),
    "forecast": ("prediction", "series"),
}
BROAD_TERMS = "design interface system data model paper research ai tool tools user app reference site page project library menu tutorial example application software language time use type suitable choose local"
WEAK = frozenset(BROAD_TERMS.split())


def tokens(text):
    text = re.sub(
        r"\b(masa depan|basis data|perangkat lunak|tolok ukur|look ahead)\b",
        lambda m: m[0].replace(" ", ""),
        text.casefold(),
    )
    return re.findall(r"[a-z0-9_]+", text)


def concepts(text):
    return {GROUPS.get(t, (t,))[0] for t in tokens(text) if t in GROUPS or t in RELATED}


def expand(query):
    raw = tokens(query[:250])
    extra = {}
    for word in raw:
        group = GROUPS.get(word, (word,))
        for term in (*group, *RELATED.get(group[0], ())):
            if term not in raw:
                extra[term] = None
    return " OR ".join(f'"{term}"' for term in list(extra)[:48])


def strength(wanted, text):
    found = concepts(text)
    direct = wanted & found
    if not direct - WEAK:
        return 0
    related = {GROUPS.get(w, (w,))[0] for t in wanted for w in RELATED.get(t, ())}
    support = (related & found) - direct - WEAK
    if len(direct) < 2 and (not support or len(wanted) < 2):
        return 0
    return len(direct) * 2 + min(2, len(support))
