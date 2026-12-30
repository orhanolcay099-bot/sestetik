"""Ses duyunca tuşa basan program (Windows, tek oyunculu oyunlar). F7: Ses Tanı, F8: Başlat/Durdur.
Kurulum: pip install "soundcard>=0.4.4" numpy pydirectinput"""
import ctypes
import json
import sys
import threading
import time
import tkinter as tk
import wave
from collections import deque
from pathlib import Path
from tkinter import ttk

import numpy as np

HIZ, ADIM, PENCERE = 48000, 1024, 2048
KLASOR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
SES, AYAR, WAV = KLASOR / "ses.npz", KLASOR / "ses_ayar.json", KLASOR / "ogrenilen.wav"

_f = np.fft.rfftfreq(PENCERE, 1 / HIZ)
_sinir = np.geomspace(100, 12000, 41)
BANTLAR = [m for a, b in zip(_sinir[:-1], _sinir[1:]) if (m := (_f >= a) & (_f < b)).any()]


def ozellik(parca):
    """Bir ses penceresinin frekans bantlarındaki gücü."""
    s = np.abs(np.fft.rfft(parca * np.hanning(PENCERE)))
    return np.sqrt(np.array([s[m].mean() for m in BANTLAR]))


def ogren(ses):
    """Kayıtta arka plandan en çok ayrılan olayı bulur: (şablon, başlangıç, bitiş)."""
    F = np.array([ozellik(ses[i:i + PENCERE]) for i in range(0, len(ses) - PENCERE, ADIM)])
    if len(F) < 50:
        raise ValueError("Kayıt çok kısa (en az 3 saniye kaydet)")
    fazla = np.maximum(F - np.median(F, axis=0) * 1.3, 0)
    e = np.convolve(fazla.sum(1), np.ones(3) / 3, "same")
    tepe = int(e.argmax())
    if e[tepe] < 1.5 * np.percentile(e, 60) or e[tepe] < 0.5:
        raise ValueError("Arka plandan ayrılan belirgin bir ses bulunamadı")
    a = b = tepe
    while a > 0 and e[a - 1] > 0.15 * e[tepe] and tepe - a < 20:
        a -= 1
    while b < len(e) - 1 and e[b + 1] > 0.15 * e[tepe] and b - a < 60:
        b += 1
    b = max(b, a + 5)
    return fazla[a:b + 1], a * ADIM, b * ADIM + PENCERE


class Dedektor:
    def __init__(self, sablon):
        self.T = sablon
        self.gecmis = deque(maxlen=200)
        self.son = deque(maxlen=len(sablon))
        self.zemin, self.n = None, 0

    def besle(self, parca):
        """Yeni pencere için benzerlik (0-1) döndürür."""
        f = ozellik(parca)
        self.gecmis.append(f)
        self.n += 1
        if len(self.gecmis) < 40:
            return 0.0
        if self.zemin is None or self.n % 10 == 0:
            self.zemin = np.median(self.gecmis, axis=0)
        self.son.append(np.maximum(f - self.zemin * 1.3, 0))
        if len(self.son) < len(self.T):
            return 0.0
        W = np.array(self.son)
        if not 0.3 < W.sum() / self.T.sum() < 3.5:  # çok kısık veya çok gür
            return 0.0
        return float((W * self.T).sum() / (np.linalg.norm(W) * np.linalg.norm(self.T) + 1e-9))


class Uygulama:
    def __init__(self, kok):
        import pydirectinput
        self.pdi = pydirectinput
        self.pdi.PAUSE = 0
        self.kok, self.durum, self.kip = kok, "Hazır", None
        self.dur = threading.Event()
        self.is_parcacigi = None
        self.f_onceki = [False, False]
        kok.title("Ses Tetik")
        kok.attributes("-topmost", True)
        try:
            kayit = json.loads(AYAR.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kayit = {}
        cerceve = ttk.Frame(kok, padding=12)
        cerceve.pack(fill="both", expand=True)
        self.giris = {}
        for i, (ad, etiket, v) in enumerate([("tus", "Basılacak tuş", "x"), ("esik", "Benzerlik (0.40-0.95)", "0.65"),
                                             ("gecikme", "Basmadan önce bekle (sn)", "0.0"),
                                             ("bekle", "Bastıktan sonra bekle (sn)", "3")]):
            ttk.Label(cerceve, text=etiket).grid(row=i, column=0, sticky="w", pady=2)
            e = self.giris[ad] = ttk.Entry(cerceve, width=10)
            e.insert(0, kayit.get(ad, v))
            e.grid(row=i, column=1, pady=2)
        for i, (yazi, komut) in enumerate([("Ses Tanı: Aç / Kapat (F7)", lambda: self.degistir("ogren")),
                                           ("Öğrenilen Sesi Dinle", self.dinle),
                                           ("Başlat / Durdur (F8)", lambda: self.degistir("izle"))], start=4):
            ttk.Button(cerceve, text=yazi, command=komut).grid(row=i, column=0, columnspan=2, sticky="ew", pady=3)
        self.etiket = ttk.Label(cerceve, wraplength=300)
        self.etiket.grid(row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.dongu_arayuz()

    def dinle(self):
        import winsound
        if WAV.exists():
            winsound.PlaySound(str(WAV), winsound.SND_FILENAME | winsound.SND_ASYNC)

    def degistir(self, kip):
        if self.is_parcacigi and self.is_parcacigi.is_alive():
            self.dur.set()
            return
        try:
            ayar = {ad: e.get().strip().lower() for ad, e in self.giris.items()}
            sayi = {k: float(ayar[k].replace(",", ".")) for k in ("esik", "gecikme", "bekle")}
            if ayar["tus"] not in self.pdi.KEYBOARD_MAPPING:
                raise ValueError("Geçersiz tuş")
            if not (0.4 <= sayi["esik"] <= 0.95 and sayi["gecikme"] >= 0 and sayi["bekle"] >= 0):
                raise ValueError("Ayar değerleri aralık dışında")
            if kip == "izle" and not SES.exists():
                raise ValueError("Önce Ses Tanı ile bir ses öğret")
            AYAR.write_text(json.dumps(ayar), encoding="utf-8")
        except (ValueError, OSError) as hata:
            self.durum = str(hata)
            return
        self.dur = threading.Event()
        self.is_parcacigi = threading.Thread(target=self.calis, args=(kip, ayar["tus"], sayi, self.dur), daemon=True)
        self.is_parcacigi.start()

    def calis(self, kip, tus, sayi, dur):
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0)
            import soundcard as sc
            hoparlor = sc.default_speaker()
            kaynak = sc.get_microphone(str(hoparlor.name), include_loopback=True)  # bilgisayarın çıkış sesi
            with kaynak.recorder(samplerate=HIZ, blocksize=ADIM) as kayitci:
                oku = lambda: kayitci.record(numframes=ADIM).mean(axis=1)
                if kip == "ogren":
                    parcalar = []
                    while not dur.is_set() and len(parcalar) < HIZ * 60 // ADIM:
                        parcalar.append(oku())
                        self.durum = f"Dinliyorum... {len(parcalar) * ADIM / HIZ:.0f} sn (bitince F7)"
                    ses = np.concatenate(parcalar)
                    sablon, a, b = ogren(ses)
                    np.savez(SES, sablon=sablon)
                    with wave.open(str(WAV), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(HIZ)
                        w.writeframes((np.clip(ses[a:b], -1, 1) * 32767).astype(np.int16).tobytes())
                    self.durum = f"Ses öğrenildi ({(b - a) / HIZ:.2f} sn). 'Dinle' ile kontrol et."
                    return
                dedektor = Dedektor(np.load(SES)["sablon"])
                tampon = np.zeros(PENCERE)
                serbest, sayac, en_yuksek = 0.0, 0, 0.0
                while not dur.is_set():
                    tampon = np.concatenate([tampon[ADIM:], oku()])
                    benzerlik = dedektor.besle(tampon)
                    en_yuksek = max(en_yuksek * 0.99, benzerlik)
                    self.durum = f"Dinliyor | son benzerlik tepe: {en_yuksek:.2f} | basış: {sayac}"
                    if benzerlik >= sayi["esik"] and time.monotonic() >= serbest:
                        sayac += 1
                        serbest = time.monotonic() + sayi["gecikme"] + max(1.0, sayi["bekle"])
                        threading.Thread(target=self.bas, args=(tus, sayi["gecikme"], dur), daemon=True).start()
                self.durum = "Durduruldu"
        except Exception as hata:
            self.durum = f"Hata: {hata}"

    def bas(self, tus, gecikme, dur):
        if dur.wait(gecikme):
            return
        self.pdi.keyDown(tus)
        time.sleep(0.08)
        self.pdi.keyUp(tus)

    def dongu_arayuz(self):
        for i, (kod, kip) in enumerate(((0x76, "ogren"), (0x77, "izle"))):
            basili = bool(ctypes.windll.user32.GetAsyncKeyState(kod) & 0x8000)
            if basili and not self.f_onceki[i]:
                self.degistir(kip)
            self.f_onceki[i] = basili
        self.etiket.config(text=self.durum)
        self.kok.after(40, self.dongu_arayuz)


if __name__ == "__main__":
    kok = tk.Tk()
    Uygulama(kok)
    kok.mainloop()
