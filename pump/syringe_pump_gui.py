#!/usr/bin/env python3
"""
Dual syringe pump GUI (Arduino + AccelStepper firmware).

Requirements:  pip install pyserial
Usage:         python syringe_pump_gui.py [--lang en|pt]

Works with two firmwares over serial (115200 baud), detected from their boot banner:

  Pump firmware ("Pumps" tab):
    <1|2> DIAM/FLOW/LEAD <value>, <1|2> DIR 1/-1, <1|2> START/STOP/EN/DIS/INFO
    ALL START/STOP/EN/DIS/INFO

  Lead screw test firmware ("Lead screw calibration" tab):
    START/STOP/ENABLE/DISABLE, LEAD <mm/rev>, MOVE <mm>
    <1|2> START/STOP/ENABLE/DISABLE, <1|2> CAL <mm>

The interface language (English / Portuguese) can be switched at runtime.
"""
import argparse
import math
import queue
import re
import statistics
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

try:
    import serial
    import serial.tools.list_ports
except ImportError:  # let the GUI open and warn the user later
    serial = None

BAUD = 115200
STEPS_PER_REV = 6400.0      # must match the firmware
CMD_GAP_S = 0.08            # delay between commands (Arduino RX buffer is only 64 bytes)
WARN_SPS = 2500.0           # above this, runSpeed() with 2 motors on an Uno may miss steps
TICK_MS = 200

# Typical inner diameters (mm) - verify against your syringe manufacturer/lot.
# The first entry (None) is the "custom" option, whose label is translated.
SYRINGES = [
    (None, None),
    ("BD Plastipak 1 mL (4.78 mm)", 4.78),
    ("BD Plastipak 3 mL (8.66 mm)", 8.66),
    ("BD Plastipak 5 mL (12.06 mm)", 12.06),
    ("BD Plastipak 10 mL (14.50 mm)", 14.50),
    ("BD Plastipak 20 mL (19.13 mm)", 19.13),
    ("BD Plastipak 30 mL (21.59 mm)", 21.59),
    ("BD Plastipak 60 mL (26.59 mm)", 26.59),
    ("Hamilton 1001 1 mL (4.61 mm)", 4.61),
    ("Hamilton 1005 5 mL (10.30 mm)", 10.30),
]

# ------------------------------------------------------------------
# Translations
# ------------------------------------------------------------------
STRINGS = {
    "en": {
        "title": "Dual Syringe Pump",
        "language": "Language",
        "port": "Port",
        "connect": "Connect",
        "disconnect": "Disconnect",
        "disconnected": "● disconnected",
        "stop_all": "■ STOP ALL (Esc)",
        "both": "  Both pumps  ",
        "start_both": "▶ START both",
        "enable_both": "Enable both",
        "disable_both": "Disable both",
        "info_both": "INFO both",
        "sync_params": "Sync parameters",
        "reset_volumes": "Reset volumes",
        "serial_console": "  Serial console  ",
        "send": "Send",
        "clear": "Clear",
        "pump": "  Pump {n}  ",
        "syringe": "Syringe",
        "custom": "Custom",
        "inner_diam": "Inner diameter",
        "n_syringes": "Syringes on motor",
        "flow_is": "Flow rate is",
        "per_syringe": "per syringe",
        "total_flow": "total (all syringes)",
        "flow_split": "Per syringe: {per:.3f} µL/min   |   Total: {tot:.3f} µL/min",
        "vol_multi": "{per:.1f} µL/syringe · {tot:.1f} µL total",
        "flow": "Flow rate",
        "lead": "Lead screw pitch",
        "direction": "Direction",
        "infuse": "Infuse (+1)",
        "withdraw": "Withdraw (−1)",
        "send_all_params": "Send all parameters",
        "start": "▶ START",
        "stop": "■ STOP",
        "enable": "Enable",
        "disable": "Disable",
        "volume_est": "Estimated volume:",
        "reset": "Reset",
        "stop_at": "Stop at",
        "ul_off": "µL (0 = off)",
        "en_unknown": "EN: ?",
        "enabled": "ENABLED",
        "disabled": "DISABLED",
        "running": "RUNNING",
        "stopped": "STOPPED",
        "calc": "Plunger: {mm_min:.4f} mm/min   |   {sps:.1f} steps/s   |   {rpm:.3f} rpm",
        "high": "   ⚠ high",
        "fw_sps": "FW: {sps:.1f} steps/s",
        "invalid_title": "Invalid value",
        "invalid_msg": "{cmd}: enter a number > 0.",
        "high_speed_title": "High speed",
        "high_speed_msg": ("This gives {sps:.0f} steps/s. With two motors in runSpeed() the "
                           "Arduino may miss steps above ~{warn:.0f}. Send anyway?"),
        "pyserial_missing": "pyserial not found. Install it with:  pip install pyserial",
        "port_title": "Port",
        "choose_port": "Choose a serial port.",
        "open_err": "Could not open port",
        "connected_log": "# Connected to {port}. Waiting for the Arduino to reset…",
        "no_ready_log": "# 'ready' not received; syncing anyway.",
        "not_connected": "(not connected) {cmd}",
        "serial_err": "SERIAL ERROR: {err}",
        "target_reached": "# Pump {n}: target of {tgt:g} µL reached → STOP",
        "quit_title": "Quit",
        "quit_msg": "Stop the pumps before quitting?",
        # firmware detection
        "firmware": "Firmware:",
        "fw_unknown": "?",
        "fw_pump": "pump",
        "fw_cal": "lead screw test",
        "fw_cal_detected": "# Lead screw test firmware detected → calibration tab.",
        "fw_pump_detected": "# Pump firmware detected.",
        # tabs
        "tab_pumps": "  Pumps  ",
        "tab_cal": "  Lead screw calibration  ",
        # calibration tab
        "cal_settings": "  Test firmware settings (both motors)  ",
        "cal_lead": "Lead screw pitch",
        "cal_move": "Oscillation amplitude",
        "cal_confirmed": "Firmware: lead = {lead}   |   amplitude = {move}",
        "cal_help": ("Procedure: zero a dial gauge on the carriage → move a known "
                     "distance → type the measured distance and add it. Repeat in both "
                     "directions and with different distances. Corrected lead = measured "
                     "distance × 6400 / steps sent."),
        "osc_both": "▶ Oscillate both",
        "stop_both": "■ Stop both",
        "motor": "  Motor {n}  ",
        "oscillate": "▶ Oscillate",
        "oscillating": "OSCILLATING",
        "idle": "IDLE",
        "move_dist": "Move distance",
        "move_plus": "Move +",
        "move_minus": "Move −",
        "last_move_none": "Last move: —",
        "last_move": "Last move: {steps} steps = {mm:.4f} mm at lead {lead:.4f}",
        "measured": "Measured distance",
        "add_meas": "Add",
        "col_cmd": "Commanded (mm)",
        "col_steps": "Steps",
        "col_meas": "Measured (mm)",
        "col_lead": "Lead (mm/rev)",
        "col_err": "Error (%)",
        "mean_none": "Corrected lead: —",
        "mean_one": "Corrected lead: {mean:.5f} mm/rev  (n = 1)",
        "mean_many": "Corrected lead: {mean:.5f} ± {sd:.5f} mm/rev  (n = {n})",
        "send_lead": "Send as LEAD",
        "use_in_pump": "Use in Pump {n}",
        "remove_sel": "Remove selected",
        "no_move_title": "No move",
        "no_move_msg": "Make a move first, then type the measured distance.",
        "lead_unknown_log": "# Lead not confirmed by firmware; using the value in the field ({lead:.4f}).",
        "copied_to_pump": "# Lead {lead:.5f} copied to Pump {n}. Send it to the pump firmware when connected to it.",
    },
    "pt": {
        "title": "Bomba de Seringa Dupla",
        "language": "Idioma",
        "port": "Porta",
        "connect": "Conectar",
        "disconnect": "Desconectar",
        "disconnected": "● desconectado",
        "stop_all": "■ PARAR TUDO (Esc)",
        "both": "  Ambas as bombas  ",
        "start_both": "▶ START ambas",
        "enable_both": "Habilitar ambas",
        "disable_both": "Desabilitar ambas",
        "info_both": "INFO ambas",
        "sync_params": "Sincronizar parâmetros",
        "reset_volumes": "Zerar volumes",
        "serial_console": "  Console serial  ",
        "send": "Enviar",
        "clear": "Limpar",
        "pump": "  Bomba {n}  ",
        "syringe": "Seringa",
        "custom": "Personalizado",
        "inner_diam": "Diâmetro interno",
        "n_syringes": "Seringas no motor",
        "flow_is": "Vazão informada",
        "per_syringe": "por seringa",
        "total_flow": "total (todas as seringas)",
        "flow_split": "Por seringa: {per:.3f} µL/min   |   Total: {tot:.3f} µL/min",
        "vol_multi": "{per:.1f} µL/seringa · {tot:.1f} µL total",
        "flow": "Vazão",
        "lead": "Passo do fuso",
        "direction": "Sentido",
        "infuse": "Infundir (+1)",
        "withdraw": "Retirar (−1)",
        "send_all_params": "Enviar todos os parâmetros",
        "start": "▶ START",
        "stop": "■ STOP",
        "enable": "Habilitar",
        "disable": "Desabilitar",
        "volume_est": "Volume estimado:",
        "reset": "Zerar",
        "stop_at": "Parar em",
        "ul_off": "µL (0 = desl.)",
        "en_unknown": "EN: ?",
        "enabled": "HABILITADA",
        "disabled": "DESABILITADA",
        "running": "RODANDO",
        "stopped": "PARADA",
        "calc": "Êmbolo: {mm_min:.4f} mm/min   |   {sps:.1f} passos/s   |   {rpm:.3f} rpm",
        "high": "   ⚠ alto",
        "fw_sps": "FW: {sps:.1f} passos/s",
        "invalid_title": "Valor inválido",
        "invalid_msg": "{cmd}: informe um número > 0.",
        "high_speed_title": "Velocidade alta",
        "high_speed_msg": ("Isso dá {sps:.0f} passos/s. Com dois motores em runSpeed() o "
                           "Arduino pode perder passos acima de ~{warn:.0f}. Enviar mesmo assim?"),
        "pyserial_missing": "pyserial não encontrado. Instale com:  pip install pyserial",
        "port_title": "Porta",
        "choose_port": "Escolha uma porta serial.",
        "open_err": "Erro ao abrir a porta",
        "connected_log": "# Conectado em {port}. Aguardando o Arduino reiniciar…",
        "no_ready_log": "# 'ready' não recebido; sincronizando mesmo assim.",
        "not_connected": "(não conectado) {cmd}",
        "serial_err": "ERRO SERIAL: {err}",
        "target_reached": "# Bomba {n}: alvo de {tgt:g} µL atingido → STOP",
        "quit_title": "Sair",
        "quit_msg": "Parar as bombas antes de sair?",
        # firmware detection
        "firmware": "Firmware:",
        "fw_unknown": "?",
        "fw_pump": "bomba",
        "fw_cal": "teste do fuso",
        "fw_cal_detected": "# Firmware de teste do fuso detectado → aba de calibração.",
        "fw_pump_detected": "# Firmware da bomba detectado.",
        # tabs
        "tab_pumps": "  Bombas  ",
        "tab_cal": "  Calibração do fuso  ",
        # calibration tab
        "cal_settings": "  Configuração do firmware de teste (ambos os motores)  ",
        "cal_lead": "Passo do fuso",
        "cal_move": "Amplitude da oscilação",
        "cal_confirmed": "Firmware: passo = {lead}   |   amplitude = {move}",
        "cal_help": ("Procedimento: zere o relógio comparador no carro → mova "
                     "uma distância conhecida → digite a distância medida e adicione. Repita "
                     "nos dois sentidos e com distâncias diferentes. Passo corrigido = "
                     "distância medida × 6400 / passos enviados."),
        "osc_both": "▶ Oscilar ambos",
        "stop_both": "■ Parar ambos",
        "motor": "  Motor {n}  ",
        "oscillate": "▶ Oscilar",
        "oscillating": "OSCILANDO",
        "idle": "PARADO",
        "move_dist": "Distância",
        "move_plus": "Mover +",
        "move_minus": "Mover −",
        "last_move_none": "Último movimento: —",
        "last_move": "Último movimento: {steps} passos = {mm:.4f} mm com passo {lead:.4f}",
        "measured": "Distância medida",
        "add_meas": "Adicionar",
        "col_cmd": "Comandado (mm)",
        "col_steps": "Passos",
        "col_meas": "Medido (mm)",
        "col_lead": "Passo (mm/rev)",
        "col_err": "Erro (%)",
        "mean_none": "Passo corrigido: —",
        "mean_one": "Passo corrigido: {mean:.5f} mm/rev  (n = 1)",
        "mean_many": "Passo corrigido: {mean:.5f} ± {sd:.5f} mm/rev  (n = {n})",
        "send_lead": "Enviar como LEAD",
        "use_in_pump": "Usar na Bomba {n}",
        "remove_sel": "Remover selecionada",
        "no_move_title": "Sem movimento",
        "no_move_msg": "Faça um movimento primeiro e depois digite a distância medida.",
        "lead_unknown_log": "# Passo não confirmado pelo firmware; usando o valor do campo ({lead:.4f}).",
        "copied_to_pump": "# Passo {lead:.5f} copiado para a Bomba {n}. Envie ao firmware da bomba quando estiver conectado a ele.",
    },
}
LANG_NAMES = {"en": "English", "pt": "Português"}


def calc_sps(diam_mm, flow_ul_min, lead_mm_rev):
    """Same math as the firmware's updateSpeed(). Returns (steps/s, mm/min, rpm)."""
    area = math.pi * (diam_mm / 2) ** 2
    if area <= 0 or flow_ul_min <= 0 or lead_mm_rev <= 0:
        return 0.0, 0.0, 0.0
    v_mm_s = (flow_ul_min / 60.0) / area
    sps = v_mm_s * STEPS_PER_REV / lead_mm_rev
    rpm = sps / STEPS_PER_REV * 60.0
    return sps, v_mm_s * 60.0, rpm


def place_side_by_side(parent, panels):
    """Grid panels in equal-width columns."""
    for i, panel in enumerate(panels):
        parent.columnconfigure(i, weight=1, uniform="panels")
        panel.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 5, 0 if i == len(panels) - 1 else 5))
    parent.rowconfigure(0, weight=1)


# ------------------------------------------------------------------
class SerialLink:
    """Reader and writer threads; everything goes back to the GUI through a queue."""

    def __init__(self):
        self.ser = None
        self.rx = queue.Queue()
        self.tx = queue.Queue()
        self._stop = threading.Event()

    @property
    def is_open(self):
        return self.ser is not None and self.ser.is_open

    def open(self, port):
        self.ser = serial.Serial(port, BAUD, timeout=0.1)
        self._stop.clear()
        with self.tx.mutex:
            self.tx.queue.clear()
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._writer, daemon=True).start()

    def close(self):
        self._stop.set()
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def send(self, cmd):
        if self.is_open:
            self.tx.put(cmd)

    def _reader(self):
        buf = b""
        while not self._stop.is_set():
            try:
                data = self.ser.read(256)
            except Exception as e:
                if not self._stop.is_set():
                    self.rx.put(("error", str(e)))
                return
            if data:
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self.rx.put(("line", line.decode(errors="replace").strip()))

    def _writer(self):
        while not self._stop.is_set():
            try:
                cmd = self.tx.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self.ser.write((cmd + "\n").encode())
                self.ser.flush()
            except Exception as e:
                if not self._stop.is_set():
                    self.rx.put(("error", str(e)))
                return
            self.rx.put(("sent", cmd))
            time.sleep(CMD_GAP_S)


# ------------------------------------------------------------------
class PumpPanel(ttk.LabelFrame):
    def __init__(self, master, app, idx):
        super().__init__(master, padding=10)
        self.app = app
        self.idx = idx
        app.tr(self, "pump", n=idx)

        # editable parameters
        self.v_syr = tk.StringVar()
        self.v_diam = tk.StringVar(value="8.66")
        self.v_flow = tk.StringVar(value="100.0")
        self.v_lead = tk.StringVar(value="0.9950")
        self.v_dir = tk.IntVar(value=1)
        self.v_target = tk.StringVar(value="0")
        # several identical syringes can sit on the same pusher block
        self.v_nsyr = tk.IntVar(value=1)
        self.v_flow_mode = tk.StringVar(value="per")   # "per" syringe or "total"

        # state confirmed by the Arduino
        self.enabled = None
        self.running = False
        self.conf_flow = None
        self.fw_sps = None
        self.dispensed_ul = 0.0    # per syringe (the firmware only knows one syringe)
        self._last_t = None

        self._build()
        for v in (self.v_diam, self.v_flow, self.v_lead):
            v.trace_add("write", lambda *_: self.update_calc())
        self.retranslate()

    # ---------- layout ----------
    def _build(self):
        t = self.app.tr
        r = 0
        t(ttk.Label(self), "syringe").grid(row=r, column=0, sticky="w")
        self.cb_syr = ttk.Combobox(self, textvariable=self.v_syr, state="readonly", width=30)
        self.cb_syr.grid(row=r, column=1, columnspan=3, sticky="ew", pady=2)
        self.cb_syr.bind("<<ComboboxSelected>>", self._on_syringe)
        self._syr_idx = 2          # BD Plastipak 3 mL (8.66 mm), matches the default diameter

        r += 1
        self._param_row(r, "inner_diam", self.v_diam, "mm", "DIAM")

        r += 1
        t(ttk.Label(self), "n_syringes").grid(row=r, column=0, sticky="w")
        fn = ttk.Frame(self)
        fn.grid(row=r, column=1, columnspan=3, sticky="w", pady=2)
        for n in (1, 2):
            ttk.Radiobutton(fn, text=str(n), variable=self.v_nsyr, value=n,
                            command=self._on_syringe_count).pack(side="left", padx=(0, 10))

        r += 1
        t(ttk.Label(self), "flow_is").grid(row=r, column=0, sticky="w")
        fm = ttk.Frame(self)
        fm.grid(row=r, column=1, columnspan=3, sticky="w", pady=2)
        self.rb_mode = [
            t(ttk.Radiobutton(fm, variable=self.v_flow_mode, value="per",
                              command=self._on_syringe_count), "per_syringe"),
            t(ttk.Radiobutton(fm, variable=self.v_flow_mode, value="total",
                              command=self._on_syringe_count), "total_flow"),
        ]
        self.rb_mode[0].pack(side="left")
        self.rb_mode[1].pack(side="left", padx=10)

        r += 1
        self._param_row(r, "flow", self.v_flow, "µL/min", "FLOW")
        r += 1
        self._param_row(r, "lead", self.v_lead, "mm/rev", "LEAD")

        r += 1
        t(ttk.Label(self), "direction").grid(row=r, column=0, sticky="w")
        fd = ttk.Frame(self)
        fd.grid(row=r, column=1, columnspan=3, sticky="w", pady=2)
        t(ttk.Radiobutton(fd, variable=self.v_dir, value=1, command=self._send_dir),
          "infuse").pack(side="left")
        t(ttk.Radiobutton(fd, variable=self.v_dir, value=-1, command=self._send_dir),
          "withdraw").pack(side="left", padx=8)

        r += 1
        t(ttk.Button(self, command=self.send_all_params), "send_all_params").grid(
            row=r, column=0, columnspan=4, sticky="ew", pady=(6, 4))

        r += 1
        self.lbl_calc = ttk.Label(self, foreground="#444", justify="left")
        self.lbl_calc.grid(row=r, column=0, columnspan=4, sticky="w", pady=(0, 6))

        r += 1
        ttk.Separator(self).grid(row=r, column=0, columnspan=4, sticky="ew", pady=4)

        r += 1
        fb = ttk.Frame(self)
        fb.grid(row=r, column=0, columnspan=4, sticky="ew")
        for c in range(4):
            fb.columnconfigure(c, weight=1)
        for col, (key, cmd, style) in enumerate((("start", "START", "Start.TButton"),
                                                 ("stop", "STOP", "Stop.TButton"),
                                                 ("enable", "EN", "TButton"),
                                                 ("disable", "DIS", "TButton"))):
            t(ttk.Button(fb, style=style, command=lambda c=cmd: self._cmd(c)), key).grid(
                row=0, column=col, sticky="ew", padx=1)

        r += 1
        st = ttk.Frame(self)
        st.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(8, 2))
        self.lbl_en = tk.Label(st, width=13, relief="groove", font=("Segoe UI", 9, "bold"))
        self.lbl_en.pack(side="left", padx=(0, 4))
        self.lbl_run = tk.Label(st, width=13, relief="groove", font=("Segoe UI", 9, "bold"))
        self.lbl_run.pack(side="left", padx=4)
        ttk.Button(st, text="INFO", width=6, command=lambda: self._cmd("INFO")).pack(side="right")
        self.lbl_sps = ttk.Label(st, text="")
        self.lbl_sps.pack(side="right", padx=6)

        r += 1
        fv = ttk.Frame(self)
        fv.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        t(ttk.Label(fv), "volume_est").pack(side="left")
        self.lbl_vol = ttk.Label(fv, text="0.0 µL", font=("Segoe UI", 11, "bold"))
        self.lbl_vol.pack(side="left", padx=4)
        t(ttk.Button(fv, width=6, command=self.reset_volume), "reset").pack(side="right")
        r += 1
        ft = ttk.Frame(self)
        ft.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        t(ttk.Label(ft), "stop_at").pack(side="left")
        ttk.Entry(ft, textvariable=self.v_target, width=10).pack(side="left", padx=4)
        t(ttk.Label(ft), "ul_off").pack(side="left")

        self.columnconfigure(1, weight=1)

    def _param_row(self, r, label_key, var, unit, cmd):
        self.app.tr(ttk.Label(self), label_key).grid(row=r, column=0, sticky="w")
        e = ttk.Entry(self, textvariable=var, width=12)
        e.grid(row=r, column=1, sticky="ew", pady=2)
        e.bind("<Return>", lambda _e: self._send_param(cmd, var))
        ttk.Label(self, text=unit, width=7).grid(row=r, column=2, sticky="w", padx=4)
        self.app.tr(ttk.Button(self, width=7, command=lambda: self._send_param(cmd, var)),
                    "send").grid(row=r, column=3)

    def retranslate(self):
        """Refresh texts that are computed rather than registered."""
        labels = [self.app.T("custom")] + [name for name, _ in SYRINGES[1:]]
        self.cb_syr["values"] = labels
        self.v_syr.set(labels[self._syr_idx])
        self._update_mode_state()
        self._refresh_volume()
        self.update_calc()
        self.refresh_status()
        if self.fw_sps is not None:
            self.lbl_sps.config(text=self.app.T("fw_sps", sps=self.fw_sps))

    # ---------- actions ----------
    def _on_syringe(self, _e=None):
        self._syr_idx = self.cb_syr.current()
        diam = SYRINGES[self._syr_idx][1]
        if diam is not None:
            self.v_diam.set(f"{diam:.2f}")
            self._send_param("DIAM", self.v_diam)

    @staticmethod
    def _num(var):
        try:
            return float(var.get().replace(",", "."))
        except ValueError:
            return None

    def _n(self):
        return max(1, self.v_nsyr.get())

    def _total_mode(self):
        return self._n() > 1 and self.v_flow_mode.get() == "total"

    def per_syringe_flow(self, entered=None):
        """Flow through ONE syringe, which is what the firmware's FLOW expects."""
        f = self._num(self.v_flow) if entered is None else entered
        if f is None:
            return None
        return f / self._n() if self._total_mode() else f

    def _update_mode_state(self):
        state = "normal" if self._n() > 1 else "disabled"
        for rb in self.rb_mode:
            rb.config(state=state)

    def _on_syringe_count(self):
        self._update_mode_state()
        self.update_calc()
        self._refresh_volume()
        # in "total" mode the per-syringe flow sent to the firmware changes
        if self.app.link.is_open and self.app.firmware == "pump":
            self._send_param("FLOW", self.v_flow)

    def _send_param(self, cmd, var):
        T = self.app.T
        val = self._num(var)
        if val is None or val <= 0:
            messagebox.showwarning(T("invalid_title"), T("invalid_msg", cmd=cmd))
            return
        if cmd == "FLOW":
            val = self.per_syringe_flow(val)
            sps, _, _ = calc_sps(self._num(self.v_diam) or 0, val, self._num(self.v_lead) or 0)
            if sps > WARN_SPS and not messagebox.askyesno(
                    T("high_speed_title"), T("high_speed_msg", sps=sps, warn=WARN_SPS)):
                return
        digits = 4 if cmd == "LEAD" else 3
        self.app.send(f"{self.idx} {cmd} {val:.{digits}f}")

    def send_all_params(self):
        for cmd, var in (("DIAM", self.v_diam), ("LEAD", self.v_lead), ("FLOW", self.v_flow)):
            self._send_param(cmd, var)
        self._send_dir()

    def _send_dir(self):
        self.app.send(f"{self.idx} DIR {self.v_dir.get()}")

    def _cmd(self, c):
        self.app.send(f"{self.idx} {c}")

    def reset_volume(self):
        self.dispensed_ul = 0.0
        self._refresh_volume()

    def _refresh_volume(self):
        n = self._n()
        if n == 1:
            self.lbl_vol.config(text=f"{self.dispensed_ul:.1f} µL")
        else:
            self.lbl_vol.config(text=self.app.T("vol_multi", per=self.dispensed_ul,
                                                tot=self.dispensed_ul * n))

    # ---------- calculation / status ----------
    def update_calc(self):
        d, f, l = self._num(self.v_diam), self.per_syringe_flow(), self._num(self.v_lead)
        if None in (d, f, l):
            self.lbl_calc.config(text="—")
            return
        sps, mm_min, rpm = calc_sps(d, f, l)
        txt = self.app.T("calc", mm_min=mm_min, sps=sps, rpm=rpm)
        if sps > WARN_SPS:
            txt += self.app.T("high")
        if self._n() > 1:
            txt += "\n" + self.app.T("flow_split", per=f, tot=f * self._n())
        self.lbl_calc.config(text=txt)

    def refresh_status(self):
        T = self.app.T
        if self.enabled is None:
            self.lbl_en.config(text=T("en_unknown"), bg="#ddd", fg="#333")
        elif self.enabled:
            self.lbl_en.config(text=T("enabled"), bg="#cfe8ff", fg="#003a70")
        else:
            self.lbl_en.config(text=T("disabled"), bg="#eee", fg="#777")
        if self.running:
            self.lbl_run.config(text=T("running"), bg="#2e9e44", fg="white")
        else:
            self.lbl_run.config(text=T("stopped"), bg="#ddd", fg="#333")

    def set_running(self, val):
        self.running = val
        self._last_t = time.monotonic() if val else None
        self.refresh_status()

    def set_enabled(self, val):
        self.enabled = val
        if not val:
            self.set_running(False)
        self.refresh_status()

    def set_fw_sps(self, sps):
        self.fw_sps = sps
        self.lbl_sps.config(text=self.app.T("fw_sps", sps=sps))

    def tick(self):
        """Integrate dispensed volume using the flow rate confirmed by the Arduino."""
        if self.running and self._last_t is not None:
            now = time.monotonic()
            flow = self.conf_flow if self.conf_flow is not None else (self.per_syringe_flow() or 0)
            self.dispensed_ul += flow * (now - self._last_t) / 60.0
            self._last_t = now
            self._refresh_volume()
            # the target is in the same terms as the entered flow (per syringe or total)
            target = self._num(self.v_target) or 0
            done = self.dispensed_ul * (self._n() if self._total_mode() else 1)
            if target > 0 and done >= target:
                self._cmd("STOP")
                self.set_running(False)
                self.app.log(self.app.T("target_reached", n=self.idx, tgt=target), "info")


# ------------------------------------------------------------------
# Lead screw calibration (for the oscillation / CAL test firmware)
# ------------------------------------------------------------------
class CalMotorPanel(ttk.LabelFrame):
    COLS = ("cmd", "steps", "meas", "lead", "err")
    COL_KEYS = ("col_cmd", "col_steps", "col_meas", "col_lead", "col_err")

    def __init__(self, master, app, idx):
        super().__init__(master, padding=10)
        self.app = app
        self.idx = idx
        app.tr(self, "motor", n=idx)

        self.v_dist = tk.StringVar(value="1.0")
        self.v_meas = tk.StringVar()
        self.oscillating = False
        self.last_move = None      # dict(steps, mm, lead) of the last CAL move
        self.rows = []             # measurements: dict(cmd, steps, meas, lead, err)
        self._build()
        self.retranslate()

    def _build(self):
        t = self.app.tr
        self.columnconfigure(1, weight=1)

        # oscillation controls
        fo = ttk.Frame(self)
        fo.grid(row=0, column=0, columnspan=4, sticky="ew")
        t(ttk.Button(fo, style="Start.TButton", command=lambda: self._cmd("START")),
          "oscillate").pack(side="left", padx=1)
        t(ttk.Button(fo, style="Stop.TButton", command=lambda: self._cmd("STOP")),
          "stop").pack(side="left", padx=1)
        t(ttk.Button(fo, command=lambda: self._cmd("ENABLE")), "enable").pack(side="left", padx=1)
        t(ttk.Button(fo, command=lambda: self._cmd("DISABLE")), "disable").pack(side="left", padx=1)
        self.lbl_state = tk.Label(self, width=13, relief="groove", font=("Segoe UI", 9, "bold"))
        self.lbl_state.grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

        ttk.Separator(self).grid(row=2, column=0, columnspan=4, sticky="ew", pady=8)

        # calibration move
        t(ttk.Label(self), "move_dist").grid(row=3, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.v_dist, width=10).grid(row=3, column=1, sticky="ew")
        ttk.Label(self, text="mm").grid(row=3, column=2, sticky="w", padx=4)
        fm = ttk.Frame(self)
        fm.grid(row=3, column=3, sticky="e")
        t(ttk.Button(fm, width=8, command=lambda: self._move(+1)), "move_plus").pack(side="left", padx=1)
        t(ttk.Button(fm, width=8, command=lambda: self._move(-1)), "move_minus").pack(side="left", padx=1)

        self.lbl_last = ttk.Label(self, foreground="#444")
        self.lbl_last.grid(row=4, column=0, columnspan=4, sticky="w", pady=(4, 6))

        t(ttk.Label(self), "measured").grid(row=5, column=0, sticky="w")
        e = ttk.Entry(self, textvariable=self.v_meas, width=10)
        e.grid(row=5, column=1, sticky="ew")
        e.bind("<Return>", lambda _e: self._add_measurement())
        ttk.Label(self, text="mm").grid(row=5, column=2, sticky="w", padx=4)
        t(ttk.Button(self, command=self._add_measurement), "add_meas").grid(row=5, column=3, sticky="e")

        # measurement table
        self.tree = ttk.Treeview(self, columns=self.COLS, show="headings", height=6)
        for c in self.COLS:
            self.tree.column(c, width=70, minwidth=50, anchor="e", stretch=True)
        self.tree.grid(row=6, column=0, columnspan=4, sticky="nsew", pady=(8, 4))
        self.rowconfigure(6, weight=1)

        self.lbl_mean = ttk.Label(self, font=("Segoe UI", 10, "bold"))
        self.lbl_mean.grid(row=7, column=0, columnspan=4, sticky="w", pady=(2, 6))

        fb = ttk.Frame(self)
        fb.grid(row=8, column=0, columnspan=4, sticky="ew")
        t(ttk.Button(fb, command=self._send_lead), "send_lead").pack(side="left", padx=1)
        t(ttk.Button(fb, command=self._use_in_pump), "use_in_pump", n=self.idx).pack(side="left", padx=1)
        t(ttk.Button(fb, command=self._remove_selected), "remove_sel").pack(side="right", padx=1)
        t(ttk.Button(fb, command=self._clear), "clear").pack(side="right", padx=1)

    def retranslate(self):
        for c, k in zip(self.COLS, self.COL_KEYS):
            self.tree.heading(c, text=self.app.T(k))
        self._refresh_state()
        self._refresh_last()
        self._refresh_mean()

    # ---------- actions ----------
    def _cmd(self, c):
        self.app.send(f"{self.idx} {c}")

    def _move(self, sign):
        dist = PumpPanel._num(self.v_dist)
        if dist is None or dist <= 0:
            messagebox.showwarning(self.app.T("invalid_title"),
                                   self.app.T("invalid_msg", cmd="CAL"))
            return
        self.app.send(f"{self.idx} CAL {sign * dist:.3f}")

    def on_move_echo(self, dist_mm):
        """Firmware confirmed 'Motor N -> d mm'; record exactly what it commanded."""
        lead = self.app.cal_lead
        if lead is None:
            lead = PumpPanel._num(self.app.cal_tab.v_lead) or 1.0
            self.app.log(self.app.T("lead_unknown_log", lead=lead), "info")
        steps = int(dist_mm * STEPS_PER_REV / lead)        # C cast truncates toward zero
        self.last_move = {"steps": abs(steps), "mm": abs(steps) * lead / STEPS_PER_REV,
                          "lead": lead}
        self.oscillating = False
        self._refresh_state()
        self._refresh_last()

    def _add_measurement(self):
        T = self.app.T
        if not self.last_move or self.last_move["steps"] == 0:
            messagebox.showwarning(T("no_move_title"), T("no_move_msg"))
            return
        meas = PumpPanel._num(self.v_meas)
        if meas is None or meas == 0:
            messagebox.showwarning(T("invalid_title"), T("invalid_msg", cmd=T("measured")))
            return
        meas = abs(meas)
        lm = self.last_move
        lead_true = meas * STEPS_PER_REV / lm["steps"]
        err = (meas - lm["mm"]) / lm["mm"] * 100.0
        row = {"cmd": lm["mm"], "steps": lm["steps"], "meas": meas, "lead": lead_true, "err": err}
        self.rows.append(row)
        self.tree.insert("", "end", values=(f"{row['cmd']:.4f}", row["steps"], f"{meas:.4f}",
                                            f"{lead_true:.5f}", f"{err:+.3f}"))
        self.v_meas.set("")
        self._refresh_mean()

    def _remove_selected(self):
        items = list(self.tree.get_children())
        for sel in self.tree.selection():
            i = items.index(sel)
            self.rows[i] = None
            self.tree.delete(sel)
        self.rows = [r for r in self.rows if r is not None]
        self._refresh_mean()

    def _clear(self):
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        self._refresh_mean()

    def mean_lead(self):
        if not self.rows:
            return None
        return statistics.mean(r["lead"] for r in self.rows)

    def _send_lead(self):
        m = self.mean_lead()
        if m is not None:
            self.app.send(f"LEAD {m:.4f}")

    def _use_in_pump(self):
        m = self.mean_lead()
        if m is None:
            return
        self.app.pumps[self.idx - 1].v_lead.set(f"{m:.4f}")
        self.app.log(self.app.T("copied_to_pump", lead=m, n=self.idx), "info")

    # ---------- display ----------
    def set_oscillating(self, val):
        self.oscillating = val
        self._refresh_state()

    def _refresh_state(self):
        if self.oscillating:
            self.lbl_state.config(text=self.app.T("oscillating"), bg="#2e9e44", fg="white")
        else:
            self.lbl_state.config(text=self.app.T("idle"), bg="#ddd", fg="#333")

    def _refresh_last(self):
        if self.last_move:
            self.lbl_last.config(text=self.app.T("last_move", **self.last_move))
        else:
            self.lbl_last.config(text=self.app.T("last_move_none"))

    def _refresh_mean(self):
        T = self.app.T
        n = len(self.rows)
        if n == 0:
            self.lbl_mean.config(text=T("mean_none"))
        elif n == 1:
            self.lbl_mean.config(text=T("mean_one", mean=self.rows[0]["lead"]))
        else:
            leads = [r["lead"] for r in self.rows]
            self.lbl_mean.config(text=T("mean_many", mean=statistics.mean(leads),
                                        sd=statistics.stdev(leads), n=n))


class CalTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=(10, 8))
        self.app = app
        t = app.tr
        self.v_lead = tk.StringVar(value="1.0000")
        self.v_move = tk.StringVar(value="1.000")

        cfg = t(ttk.LabelFrame(self, padding=(10, 6)), "cal_settings")
        cfg.pack(fill="x")
        for r, (key, var, unit, cmd) in enumerate((("cal_lead", self.v_lead, "mm/rev", "LEAD"),
                                                   ("cal_move", self.v_move, "mm", "MOVE"))):
            t(ttk.Label(cfg), key).grid(row=r, column=0, sticky="w")
            e = ttk.Entry(cfg, textvariable=var, width=10)
            e.grid(row=r, column=1, padx=4, pady=2)
            e.bind("<Return>", lambda _e, c=cmd, v=var: self._send(c, v))
            ttk.Label(cfg, text=unit, width=7).grid(row=r, column=2, sticky="w")
            t(ttk.Button(cfg, width=7, command=lambda c=cmd, v=var: self._send(c, v)),
              "send").grid(row=r, column=3)
        fb = ttk.Frame(cfg)
        fb.grid(row=0, column=4, rowspan=2, padx=(24, 0), sticky="w")
        for key, cmd, style in (("osc_both", "START", "Start.TButton"),
                                ("stop_both", "STOP", "Stop.TButton"),
                                ("enable_both", "ENABLE", "TButton"),
                                ("disable_both", "DISABLE", "TButton")):
            t(ttk.Button(fb, style=style, command=lambda c=cmd: app.send(c)), key).pack(
                side="left", padx=1)
        self.lbl_conf = ttk.Label(cfg, foreground="#444")
        self.lbl_conf.grid(row=2, column=0, columnspan=5, sticky="w", pady=(6, 0))

        self.lbl_help = t(ttk.Label(self, foreground="#555", wraplength=940, justify="left"),
                          "cal_help")
        self.lbl_help.pack(fill="x", pady=(8, 4))

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True)
        self.motors = [CalMotorPanel(mid, app, 1), CalMotorPanel(mid, app, 2)]
        place_side_by_side(mid, self.motors)

    def _send(self, cmd, var):
        val = PumpPanel._num(var)
        if val is None or val <= 0:
            messagebox.showwarning(self.app.T("invalid_title"), self.app.T("invalid_msg", cmd=cmd))
            return
        self.app.send(f"{cmd} {val:.4f}" if cmd == "LEAD" else f"{cmd} {val:.3f}")

    def retranslate(self):
        a = self.app
        lead = f"{a.cal_lead:.4f} mm/rev" if a.cal_lead is not None else "?"
        move = f"{a.cal_move:.3f} mm" if a.cal_move is not None else "?"
        self.lbl_conf.config(text=a.T("cal_confirmed", lead=lead, move=move))
        for m in self.motors:
            m.retranslate()


# ------------------------------------------------------------------
class App(tk.Tk):
    RE_STARTED = re.compile(r"^Pump (\d) started")
    RE_STOPPED = re.compile(r"^Pump (\d) stopped")
    RE_EN = re.compile(r"^Pump (\d) enabled")
    RE_DIS = re.compile(r"^Pump (\d) disabled")
    RE_PARAM = re.compile(r"^Pump (\d) (diameter|flow|lead) -> ([-\d.]+)")
    RE_DIR = re.compile(r"^Pump (\d) direction -> (FORWARD|REVERSE)")
    RE_INFO_HDR = re.compile(r"^=== Pump (\d) ===")
    RE_INFO_KV = re.compile(r"^([A-Za-z/ ()]+?):\s+(.+)$")
    # lead screw test firmware
    RE_CAL_BANNER = re.compile(r"^STEPS_PER_REV:")
    RE_CAL_LEAD = re.compile(r"^Lead (?:\(mm/rev\):|->)\s*([-\d.]+)")
    RE_CAL_MOVE = re.compile(r"^Move (?:\(mm\):|->)\s*([-\d.]+)")
    RE_CAL_MOTOR_MOVE = re.compile(r"^Motor (\d) -> ([-\d.]+) mm")
    RE_CAL_MOTOR_OSC = re.compile(r"^Motor (\d) oscillating")
    RE_CAL_MOTOR_STOP = re.compile(r"^Motor (\d) (stopped|disabled)")

    def __init__(self, lang="en"):
        super().__init__()
        self.lang = lang if lang in STRINGS else "en"
        self._i18n = []            # callables that re-apply translated texts
        self.minsize(1040, 800)
        self.link = SerialLink()
        self._info_pump = None
        self._sync_pending = False
        self._port = ""
        self.firmware = None       # None, "pump" or "cal"
        self.cal_lead = None       # lead / amplitude confirmed by the test firmware
        self.cal_move = None

        self._setup_styles()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind_all("<Escape>", lambda _e: self.stop_all())
        self.after(50, self._poll)
        self.after(TICK_MS, self._tick)
        self.set_language(self.lang)
        self._refresh_ports()
        if serial is None:
            self.log(self.T("pyserial_missing"), "err")

    # ---------- i18n ----------
    def T(self, key, **fmt):
        text = STRINGS[self.lang].get(key, STRINGS["en"].get(key, key))
        return text.format(**fmt) if fmt else text

    def tr(self, widget, key, **fmt):
        """Register a widget whose 'text' option follows the current language."""
        def apply():
            widget.config(text=self.T(key, **fmt))
        self._i18n.append(apply)
        apply()
        return widget

    def tr_tab(self, notebook, child, key):
        def apply():
            notebook.tab(child, text=self.T(key))
        self._i18n.append(apply)
        apply()

    def set_language(self, lang):
        self.lang = lang
        self.v_lang.set(LANG_NAMES[lang])
        self.title(self.T("title"))
        for apply in self._i18n:
            apply()
        for p in self.pumps:
            p.retranslate()
        self.cal_tab.retranslate()
        self._update_conn_widgets()

    # ---------- layout ----------
    def _setup_styles(self):
        s = ttk.Style(self)
        if "clam" in s.theme_names():
            s.theme_use("clam")
        s.configure("Start.TButton", foreground="#1b6e2c", font=("Segoe UI", 10, "bold"))
        s.configure("Stop.TButton", foreground="#a11", font=("Segoe UI", 10, "bold"))
        s.configure("BigStop.TButton", foreground="white", background="#c62828",
                    font=("Segoe UI", 11, "bold"), padding=6)
        s.map("BigStop.TButton", background=[("active", "#e53935")])

    def _build(self):
        t = self.tr
        # connection bar
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        t(ttk.Label(top), "port").pack(side="left")
        self.v_port = tk.StringVar()
        self.cb_port = ttk.Combobox(top, textvariable=self.v_port, width=24)
        self.cb_port.pack(side="left", padx=4)
        ttk.Button(top, text="↻", width=3, command=self._refresh_ports).pack(side="left")
        self.btn_conn = ttk.Button(top, command=self._toggle_conn)
        self.btn_conn.pack(side="left", padx=6)
        self.lbl_conn = ttk.Label(top)
        self.lbl_conn.pack(side="left", padx=6)

        t(ttk.Button(top, style="BigStop.TButton", command=self.stop_all),
          "stop_all").pack(side="right")

        self.v_lang = tk.StringVar(value=LANG_NAMES[self.lang])
        cb_lang = ttk.Combobox(top, textvariable=self.v_lang, values=list(LANG_NAMES.values()),
                               state="readonly", width=10)
        cb_lang.pack(side="right", padx=(4, 16))
        cb_lang.bind("<<ComboboxSelected>>", self._on_lang)
        t(ttk.Label(top), "language").pack(side="right")

        # tabs
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="x", padx=10)
        pump_tab = ttk.Frame(self.nb, padding=(0, 8))
        self.nb.add(pump_tab)
        self.tr_tab(self.nb, pump_tab, "tab_pumps")

        # global commands
        glob = t(ttk.LabelFrame(pump_tab, padding=(10, 6)), "both")
        glob.pack(fill="x")
        for key, cmd in (("start_both", "ALL START"), ("enable_both", "ALL EN"),
                         ("disable_both", "ALL DIS"), ("info_both", "ALL INFO")):
            t(ttk.Button(glob, command=lambda c=cmd: self.send(c)), key).pack(side="left", padx=3)
        t(ttk.Button(glob, command=self.sync_params), "sync_params").pack(side="left", padx=12)
        t(ttk.Button(glob, command=lambda: [p.reset_volume() for p in self.pumps]),
          "reset_volumes").pack(side="left")

        # pump panels
        mid = ttk.Frame(pump_tab, padding=(0, 8, 0, 0))
        mid.pack(fill="x")
        self.pumps = [PumpPanel(mid, self, 1), PumpPanel(mid, self, 2)]
        place_side_by_side(mid, self.pumps)

        # lead screw calibration tab
        self.cal_tab = CalTab(self.nb, self)
        self.nb.add(self.cal_tab)
        self.tr_tab(self.nb, self.cal_tab, "tab_cal")

        # serial console
        bot = t(ttk.LabelFrame(self, padding=6), "serial_console")
        bot.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        self.console = ScrolledText(bot, height=10, font=("Consolas", 9), state="disabled")
        self.console.pack(fill="both", expand=True)
        self.console.tag_config("sent", foreground="#1565c0")
        self.console.tag_config("err", foreground="#c62828")
        self.console.tag_config("info", foreground="#777")
        fe = ttk.Frame(bot)
        fe.pack(fill="x", pady=(4, 0))
        self.v_manual = tk.StringVar()
        entry = ttk.Entry(fe, textvariable=self.v_manual)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", self._send_manual)
        t(ttk.Button(fe, command=self._send_manual), "send").pack(side="left", padx=4)
        t(ttk.Button(fe, command=self._clear_console), "clear").pack(side="left")

    def _on_lang(self, _e=None):
        name = self.v_lang.get()
        code = next(k for k, v in LANG_NAMES.items() if v == name)
        self.set_language(code)

    # ---------- serial ----------
    def _refresh_ports(self):
        if serial is None:
            return
        ports = [f"{p.device} — {p.description}" for p in serial.tools.list_ports.comports()]
        self.cb_port["values"] = ports
        if ports and not self.v_port.get():
            likely = [p for p in ports
                      if any(k in p.lower() for k in ("arduino", "ch340", "usb serial", "ttyacm"))]
            self.v_port.set((likely or ports)[0])

    def _toggle_conn(self):
        if self.link.is_open:
            self.link.close()
            self._set_connected(False)
            return
        if serial is None:
            messagebox.showerror("pyserial", self.T("pyserial_missing"))
            return
        port = self.v_port.get().split(" — ")[0].strip()
        if not port:
            messagebox.showwarning(self.T("port_title"), self.T("choose_port"))
            return
        try:
            self.link.open(port)
        except Exception as e:
            messagebox.showerror(self.T("open_err"), str(e))
            return
        self._set_connected(True, port)
        self.log(self.T("connected_log", port=port), "info")
        # Opening the port resets an Uno/Nano. If "ready" never arrives, sync anyway.
        self._sync_pending = True
        self.after(3000, self._fallback_sync)

    def _fallback_sync(self):
        if self._sync_pending and self.link.is_open and self.firmware != "cal":
            self.log(self.T("no_ready_log"), "info")
            self.sync_params()

    def _set_connected(self, ok, port=""):
        self._port = port if ok else ""
        self.firmware = None
        self.cal_lead = self.cal_move = None
        self._update_conn_widgets()
        self.cal_tab.retranslate()
        if not ok:
            for m in self.cal_tab.motors:
                m.set_oscillating(False)
            for p in self.pumps:
                p.set_running(False)
                p.enabled = None
                p.refresh_status()

    def _update_conn_widgets(self):
        ok = self.link.is_open
        self.btn_conn.config(text=self.T("disconnect" if ok else "connect"))
        fw_key = {"pump": "fw_pump", "cal": "fw_cal"}.get(self.firmware, "fw_unknown")
        text = (f"● {self._port}   {self.T('firmware')} {self.T(fw_key)}" if ok
                else self.T("disconnected"))
        self.lbl_conn.config(text=text, foreground="#2e9e44" if ok else "#999")

    def _set_firmware(self, fw):
        if fw == self.firmware:
            return
        self.firmware = fw
        self._update_conn_widgets()
        if fw == "cal":
            self._sync_pending = False
            self.nb.select(self.cal_tab)
            self.log(self.T("fw_cal_detected"), "info")
        else:
            self.nb.select(0)
            self.log(self.T("fw_pump_detected"), "info")

    def stop_all(self):
        """Emergency stop: the two firmwares use different global STOP commands."""
        if self.firmware == "cal":
            self.send("STOP")
        elif self.firmware == "pump":
            self.send("ALL STOP")
        else:
            self.send("ALL STOP")
            self.send("STOP")

    def send(self, cmd):
        if not self.link.is_open:
            self.log(self.T("not_connected", cmd=cmd), "err")
            return
        self.link.send(cmd)

    def sync_params(self):
        """The firmware only computes stepsPerSec after DIAM/FLOW/LEAD are received,
        so everything must be sent after boot before START works."""
        self._sync_pending = False
        for p in self.pumps:
            p.send_all_params()
        self.send("ALL INFO")

    def _send_manual(self, _e=None):
        cmd = self.v_manual.get().strip()
        if cmd:
            self.send(cmd)
            self.v_manual.set("")

    # ---------- console ----------
    def log(self, text, tag=None):
        self.console.config(state="normal")
        self.console.insert("end", text + "\n", tag)
        if int(self.console.index("end-1c").split(".")[0]) > 2000:
            self.console.delete("1.0", "500.0")
        self.console.see("end")
        self.console.config(state="disabled")

    def _clear_console(self):
        self.console.config(state="normal")
        self.console.delete("1.0", "end")
        self.console.config(state="disabled")

    # ---------- GUI loop ----------
    def _poll(self):
        try:
            while True:
                kind, payload = self.link.rx.get_nowait()
                if kind == "line":
                    self.log(payload)
                    self._parse(payload)
                elif kind == "sent":
                    self.log(f"> {payload}", "sent")
                elif kind == "error":
                    self.log(self.T("serial_err", err=payload), "err")
                    self.link.close()
                    self._set_connected(False)
        except queue.Empty:
            pass
        self.after(50, self._poll)

    def _tick(self):
        for p in self.pumps:
            p.tick()
        self.after(TICK_MS, self._tick)

    def _pump(self, n):
        i = int(n) - 1
        return self.pumps[i] if 0 <= i < len(self.pumps) else None

    def _parse(self, line):
        """Update GUI state from firmware replies (pump or lead screw test firmware)."""
        if line.startswith("Dual syringe pump ready"):
            self._set_firmware("pump")
            if self._sync_pending:
                self.after(300, self.sync_params)
            return
        if m := self.RE_STARTED.match(line):
            self._pump(m[1]).set_running(True)
        elif m := self.RE_STOPPED.match(line):
            self._pump(m[1]).set_running(False)
        elif m := self.RE_EN.match(line):
            self._pump(m[1]).set_enabled(True)
        elif m := self.RE_DIS.match(line):
            self._pump(m[1]).set_enabled(False)
        elif m := self.RE_PARAM.match(line):
            if m[2] == "flow":
                self._pump(m[1]).conf_flow = float(m[3])
        elif m := self.RE_DIR.match(line):
            self._pump(m[1]).v_dir.set(1 if m[2] == "FORWARD" else -1)
        elif m := self.RE_INFO_HDR.match(line):
            self._info_pump = self._pump(m[1])
        elif self._info_pump and (m := self.RE_INFO_KV.match(line)):
            key = m[1].strip()
            self._apply_info(self._info_pump, key, m[2].strip())
            if key.startswith("Direction"):   # last line of an INFO block
                self._info_pump = None
        else:
            self._parse_cal(line)

    def _parse_cal(self, line):
        cal = self.cal_tab
        if self.RE_CAL_BANNER.match(line):
            self._set_firmware("cal")
        elif m := self.RE_CAL_LEAD.match(line):
            self.cal_lead = float(m[1])
            cal.v_lead.set(f"{self.cal_lead:.4f}")
            cal.retranslate()
        elif m := self.RE_CAL_MOVE.match(line):
            self.cal_move = float(m[1])
            cal.v_move.set(f"{self.cal_move:.3f}")
            cal.retranslate()
        elif m := self.RE_CAL_MOTOR_MOVE.match(line):
            self._set_firmware("cal")
            cal.motors[int(m[1]) - 1].on_move_echo(float(m[2]))
        elif m := self.RE_CAL_MOTOR_OSC.match(line):
            cal.motors[int(m[1]) - 1].set_oscillating(True)
        elif m := self.RE_CAL_MOTOR_STOP.match(line):
            cal.motors[int(m[1]) - 1].set_oscillating(False)
        elif line.startswith("Both oscillating"):
            for mp in cal.motors:
                mp.set_oscillating(True)
        elif line.startswith(("Both stopped", "Both disabled")):
            for mp in cal.motors:
                mp.set_oscillating(False)

    @staticmethod
    def _apply_info(pump, key, val):
        if key == "Enabled":
            pump.set_enabled(val == "YES")
        elif key == "Running":
            if (val == "YES") != pump.running:
                pump.set_running(val == "YES")
        elif key.startswith("Flow"):
            pump.conf_flow = float(val)
        elif key.startswith("Steps/s"):
            pump.set_fw_sps(float(val))
        elif key.startswith("Direction"):
            pump.v_dir.set(1 if val == "FORWARD" else -1)

    def _on_close(self):
        if self.link.is_open:
            answer = messagebox.askyesnocancel(self.T("quit_title"), self.T("quit_msg"))
            if answer is None:
                return
            if answer:
                try:
                    stop = b"STOP\n" if self.firmware == "cal" else b"ALL STOP\n"
                    self.link.ser.write(stop)
                    self.link.ser.flush()
                    time.sleep(0.1)
                except Exception:
                    pass
            self.link.close()
        self.destroy()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Dual syringe pump GUI")
    ap.add_argument("--lang", choices=list(STRINGS), default="en",
                    help="initial interface language (en or pt)")
    App(lang=ap.parse_args().lang).mainloop()
