# Aplicación de control de hardware para Arduino y fuente BK Precision.
# Proporciona una interfaz Tkinter para conectar dispositivos seriales,
# activar relés, enviar PWM, leer sensores analógicos y administrar secuencias.

import csv
import os
import sys
import threading
import queue
import time
import datetime
import re
import json
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import serial
import serial.tools.list_ports

ROOT_DIR = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
LOG_DIR = ROOT_DIR
SEQUENCES_FILE = os.path.join(LOG_DIR, "sequences.json")


def timestamp():
    # Genera una marca de tiempo legible para logs y registros CSV.
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class HardwareController:
    # Clase que gestiona la comunicación con el Arduino y la fuente BK Precision.
    # Incluye métodos para conectar, desconectar, enviar comandos y leer respuestas.
    def __init__(self, log_callback):
        self.arduino_ser = None
        self.bk_ser = None
        self.log_callback = log_callback
        self.lock = threading.Lock()

    def log(self, message):
        # Envia mensajes de estado a la interfaz de logs.
        self.log_callback(f"[{timestamp()}] {message}")

    def list_serial_ports(self):
        # Devuelve la lista de puertos serie disponibles en el sistema.
        return [port.device for port in serial.tools.list_ports.comports()]

    def connect_arduino(self, port, baud=115200):
        # Conecta el Arduino al puerto serie especificado.
        with self.lock:
            self.disconnect_arduino()
            self.arduino_ser = serial.Serial(port, baudrate=baud, timeout=1)
            self.log(f"Control conectado en {port} @ {baud} bps")
            self._flush_serial(self.arduino_ser)

    def connect_bk(self, port, baud=9600):
        # Conecta la fuente BK Precision al puerto serie especificado.
        with self.lock:
            self.disconnect_bk()
            self.bk_ser = None
            self.log(f"Conectando Fuente en {port} a {baud} bps...")
            try:
                self.bk_ser = serial.Serial(
                    port,
                    baudrate=baud,
                    timeout=0.2,
                    write_timeout=1,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    xonxoff=False,
                    rtscts=False,
                    dsrdtr=False,
                )
                self.log(f"Fuente conectado en {port} @ {baud} bps")
                self._flush_serial(self.bk_ser)
                return
            except Exception as exc:
                self.log(f"Error al conectar Fuente: {exc}")
                self.bk_ser = None
                raise

    def disconnect_arduino(self):
        # Cierra la conexión serial con Arduino si está abierta.
        if self.arduino_ser and self.arduino_ser.is_open:
            self.arduino_ser.close()
            self.log("Control desconectado")
        self.arduino_ser = None

    def disconnect_bk(self):
        # Cierra la conexión serial con la fuente BK si está abierta.
        if self.bk_ser and self.bk_ser.is_open:
            self.bk_ser.close()
            self.log("BK Precision desconectado")
        self.bk_ser = None

    def _flush_serial(self, ser):
        # Vacía los buffers de entrada y salida del puerto serie.
        ser.reset_input_buffer()
        ser.reset_output_buffer()

    def _read_serial_response(self, ser, timeout=1.0):
        # Lee una respuesta del puerto serie hasta que haya datos o se agote el tiempo.
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = ser.readline().decode('utf-8', errors='ignore').strip()
            if line:
                return line
            time.sleep(0.05)
        return ""

    def send_arduino(self, command):
        # Envía un comando al Arduino y devuelve la respuesta.
        with self.lock:
            if not self.arduino_ser or not self.arduino_ser.is_open:
                raise RuntimeError("Control no conectado")
            cmd = command.strip() + "\n"
            self.arduino_ser.write(cmd.encode('utf-8'))
            self.log(f"-> Control: {command}")
            response = self.arduino_ser.readline().decode('utf-8', errors='ignore').strip()
            if response:
                self.log(f"<- Control: {response}")
            return response

    def send_bk(self, command):
        # Envía un comando a la fuente BK y devuelve la respuesta.
        with self.lock:
            if not self.bk_ser or not self.bk_ser.is_open:
                raise RuntimeError("BK Precision no conectado")
            self._flush_serial(self.bk_ser)
            self.bk_ser.write(command.encode('ascii') + b'\r')
            self.bk_ser.flush()
            self.log(f"-> BK: {command}")
            time.sleep(0.25)
            response = self._read_serial_response(self.bk_ser, timeout=1.0)
            if response:
                self.log(f"<- BK: {response}")
            return response

    def control_relay(self, relay, state):
        # Envía un comando de relé al Arduino.
        return self.send_arduino(f"RELAY {relay} {state}")

    def set_pwm(self, pin, value):
        # Envía un comando PWM al Arduino.
        return self.send_arduino(f"PWM {pin} {value}")

    def read_sensor(self, channel):
        # Envía un comando de lectura analógica al Arduino.
        return self.send_arduino(f"READ A{channel}")

    def set_bk_voltage_current(self, voltage, current):
        # Configura voltaje y corriente en la fuente BK.
        try:
            v_int = int(voltage * 10)
            v_str = f"VOLT{v_int:03d}"
            self.send_bk(v_str)
        except Exception as exc:
            self.log(f"Error al establecer voltaje: {exc}")

        try:
            c_int = int(current * 10)
            c_str = f"CURR{c_int:03d}"
            self.send_bk(c_str)
        except Exception as exc:
            self.log(f"Error al establecer corriente: {exc}")

    def set_bk_output(self, enabled):
        # Activa o desactiva la salida de la fuente.
        output = "0" if enabled else "1"
        try:
            return self.send_bk(f"SOUT{output}")
        except Exception as exc:
            self.log(f"Error al controlar salida: {exc}")
            return ""

    def query_bk(self, query):
        # Consulta un valor de la fuente BK usando varios comandos soportados.
        if not query:
            return ""

        q = query.strip().upper()
        candidates = []
        if "VOLT" in q:
            candidates = ["MEAS:VOLT?", "VOLT?", "GETD"]
        elif "CURR" in q:
            candidates = ["MEAS:CURR?", "CURR?", "GETD"]
        else:
            candidates = [q]

        for command in candidates:
            response = self.send_bk(command)
            if response:
                return response
        return ""

    def parse_bk_value(self, response):
        # Extrae el valor numérico de una respuesta de la fuente BK.
        if not response:
            return ""

        text = response.strip()
        match = re.search(r'[-+]?\d+(?:[.,]\d+)?', text)
        if match:
            return match.group(0).replace(',', '.')
        return text


class App:
    # Clase principal de la aplicación Tkinter.
    # Maneja la construcción de la interfaz, eventos de usuario y la lógica de secuencias.
    def __init__(self, root):
        self.root = root
        self.root.title("Convertor Test")
        self._apply_window_icon()
        self.root.geometry("900x820")
        self.root.minsize(900, 820)
        self.root.maxsize(900, 820)

        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TFrame', background="#eaf4ff")
        style.configure('TLabelframe', background='#ffffff', borderwidth=1)
        style.configure('TLabelframe.Label', font=('Segoe UI Semibold', 10), foreground='#1f3c5c')
        style.configure('TLabel', background='#ffffff', foreground='#1f3c5c', font=('Segoe UI', 10))
        style.configure('TButton', font=('Segoe UI Semibold', 10, 'bold'), padding=(10, 6), background='#d6e8fb', foreground='#1f3c5c', borderwidth=0, relief='flat')
        style.map('TButton', background=[('active', '#c2ddf7'), ('pressed', '#accff2')], relief=[('active', 'flat'), ('pressed', 'flat')])
        style.configure('Accent.TButton', font=('Segoe UI Semibold', 10, 'bold'), background='#4d7fbf', foreground='white', borderwidth=0, relief='flat')
        style.map('Accent.TButton', background=[('active', '#4170a8'), ('pressed', '#365f92')], relief=[('active', 'flat'), ('pressed', 'flat')])
        style.configure('On.TButton', font=('Segoe UI Semibold', 10, 'bold'), background='#72a5d6', foreground='white', borderwidth=0, relief='flat')
        style.map('On.TButton', background=[('active', '#5d92c3'), ('pressed', '#4a7eb0')], relief=[('active', 'flat'), ('pressed', 'flat')])
        style.configure('Off.TButton', font=('Segoe UI Semibold', 10, 'bold'), background='#cbd9e8', foreground='#1f3c5c', borderwidth=0, relief='flat')
        style.map('Off.TButton', background=[('active', '#b6c9dd'), ('pressed', '#a0b9d3')], relief=[('active', 'flat'), ('pressed', 'flat')])
        style.configure('Danger.TButton', font=('Segoe UI Semibold', 10, 'bold'), background='#b05056', foreground='white', borderwidth=0, relief='flat')
        style.map('Danger.TButton', background=[('active', '#98454b'), ('pressed', '#7d3840')], relief=[('active', 'flat'), ('pressed', 'flat')])
        style.configure('TEntry', padding=4)
        style.configure('TCombobox', padding=4)
        style.configure('TSpinbox', padding=4)
        style.configure('Horizontal.TSeparator', background='#c2d7ed')
        style.configure('TScrollbar', troughcolor='#e6f0fb', background='#b8cfe6', bordercolor='#d7e4f1', arrowcolor='#4d4d4d')
        style.configure('TNotebook', background='#eaf4ff', borderwidth=0)
        style.configure('TNotebook.Tab', background='#d6e8fb', foreground='#1f3c5c', padding=[12, 8], borderwidth=1)
        style.map('TNotebook.Tab', background=[('selected', '#ffffff'), ('active', '#c6dff4')])
        self.root.configure(background="#eaf4ff")

        self.log_queue = queue.Queue()
        self.controller = HardwareController(self.enqueue_log)
        self.sequence_running = False
        self.sequence_stop_event = None
        self.relay_activation_start = {}
        self.activity_log_path = None
        self.sequence_file_path = SEQUENCES_FILE
        self.sequence_repeats_var = tk.IntVar(value=1)
        self.sequence_delay_var = tk.DoubleVar(value=0.5)
        self.sequence_step_active_var = tk.DoubleVar(value=1.0)
        self.sequence_step_type_var = tk.StringVar(value="Paso")
        self.sequence_bk_voltage_var = tk.DoubleVar(value=5.0)
        self.sequence_bk_current_var = tk.DoubleVar(value=0.5)
        self.sequence_wait_duration_var = tk.DoubleVar(value=1.0)
        self.sequence_name_var = tk.StringVar()
        self.relay_state = {}
        self.relay_specs = [
            {"label": "Tail Light", "relay": 1, "index": 0, "pair": False},
            {"label": "Left Light", "relay": 2, "index": 1, "pair": False},
            {"label": "Right Light", "relay": 3, "index": 2, "pair": False},
            {"label": "Stop Light", "relay": 8, "index": 3, "pair": False},
            {"label": "Left Flashing Light", "relay": [2, 7], "index": 4, "pair": True},
            {"label": "Right Flashing Light", "relay": [3, 7], "index": 5, "pair": True},
            {"label": "Stop Flashing Light", "relay": [8, 7], "index": 6, "pair": True},
            {"label": "Hazard Light", "relay": 7, "index": 7, "pair": False},
            {"label": "Reverse Light", "relay": 4, "index": 8, "pair": False},
        ]
        self.relay_indicators = {}
        self.execution_relay_labels = [spec["label"] for spec in self.relay_specs]

        # Construye la UI y configura el log y el ciclo de refresco.
        self._build_ui()
        self._prepare_activity_log()
        self._schedule_log_pump()

    def _apply_window_icon(self):
        # Fuerza un icono personalizado en la ventana Tk para evitar el icono por defecto.
        candidates = []
        if getattr(sys, 'frozen', False):
            candidates.append(sys.executable)
        candidates.append(os.path.join(ROOT_DIR, "robot.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "robot.ico"))

        for icon_path in candidates:
            if not icon_path or not os.path.exists(icon_path):
                continue
            try:
                self.root.iconbitmap(icon_path)
                return
            except Exception:
                continue

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill='both', expand=True)

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill='both', expand=True, pady=(0, 8))

        self.execution_tab = ttk.Frame(self.notebook)
        self.control_tab = ttk.Frame(self.notebook)
        self.sequence_tab = ttk.Frame(self.notebook)
        self.log_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.execution_tab, text="Ejecución")
        self.notebook.add(self.control_tab, text="Controles")
        self.notebook.add(self.sequence_tab, text="Secuencias")
        self.notebook.add(self.log_tab, text="Registro de prueba")

        self._build_execution_tab(self.execution_tab)
        self._build_connection_panel(self.control_tab)
        self._build_arduino_controls(self.control_tab)
        self._build_bk_controls(self.control_tab)
        self._build_sequence_window(self.sequence_tab)
        self._build_log_panel(self.log_tab)
        self._build_execution_tab = None

    def _build_execution_tab(self, parent):
        frame = ttk.Frame(parent, padding=12)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=2)
        frame.columnconfigure(1, weight=1)

        left_panel = ttk.Labelframe(frame, text="Secuencia en ejecución")
        left_panel.grid(column=0, row=0, sticky='nsew', padx=(0, 6), pady=4)
        left_panel.columnconfigure(0, weight=1)
        self.execution_sequence_listbox = tk.Listbox(left_panel, height=16, activestyle='none')
        self.execution_sequence_listbox.grid(column=0, row=0, sticky='nsew', padx=4, pady=4)
        execution_scroll = ttk.Scrollbar(left_panel, orient='vertical', command=self.execution_sequence_listbox.yview)
        execution_scroll.grid(column=1, row=0, sticky='ns')
        self.execution_sequence_listbox.configure(yscrollcommand=execution_scroll.set)

        right_panel = ttk.Labelframe(frame, text="Estado actual")
        right_panel.grid(column=1, row=0, sticky='nsew', padx=(6, 0), pady=4)
        right_panel.columnconfigure(1, weight=1)

        ttk.Label(right_panel, text="Paso actual:").grid(column=0, row=0, padx=4, pady=4, sticky='e')
        self.execution_current_step_var = tk.StringVar(value="No hay ejecución activa")
        ttk.Label(right_panel, textvariable=self.execution_current_step_var, wraplength=240).grid(column=1, row=0, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Repetición:").grid(column=0, row=1, padx=4, pady=4, sticky='e')
        self.execution_repeat_var = tk.StringVar(value="0 / 0")
        ttk.Label(right_panel, textvariable=self.execution_repeat_var).grid(column=1, row=1, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Fase:").grid(column=0, row=2, padx=4, pady=4, sticky='e')
        self.execution_phase_var = tk.StringVar(value="Detenido")
        ttk.Label(right_panel, textvariable=self.execution_phase_var).grid(column=1, row=2, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Tiempo restante:").grid(column=0, row=3, padx=4, pady=4, sticky='e')
        self.execution_time_remaining_var = tk.StringVar(value="00:00.0")
        ttk.Label(right_panel, textvariable=self.execution_time_remaining_var).grid(column=1, row=3, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Avance:").grid(column=0, row=4, padx=4, pady=4, sticky='e')
        self.execution_progress_var = tk.DoubleVar(value=0.0)
        self.execution_progress = ttk.Progressbar(right_panel, orient='horizontal', mode='determinate', maximum=100, variable=self.execution_progress_var)
        self.execution_progress.grid(column=0, row=5, columnspan=2, sticky='ew', padx=4, pady=(0, 8))

        ttk.Button(right_panel, text="Ir a Secuencias", command=lambda: self.notebook.select(self.sequence_tab)).grid(column=0, row=6, columnspan=2, padx=4, pady=4)

        button_frame = ttk.Frame(frame)
        button_frame.grid(column=0, row=1, columnspan=2, sticky='ew', pady=(8, 0))
        for col in range(4):
            button_frame.columnconfigure(col, weight=1)

        ttk.Button(button_frame, text="Abrir archivo", width=16, command=self.load_sequence_from_file).grid(column=0, row=0, padx=4, pady=4, sticky='ew')
        ttk.Button(button_frame, text="Lista de secuencias", width=16, command=self.show_saved_sequence_list).grid(column=1, row=0, padx=4, pady=4, sticky='ew')
        self.execution_saved_sequences_combo = ttk.Combobox(button_frame, width=24, state='readonly')
        self.execution_saved_sequences_combo.grid(column=2, row=0, padx=4, pady=4, sticky='ew')
        ttk.Button(button_frame, text="Cargar secuencia", width=16, command=self.load_selected_sequence_from_execution).grid(column=3, row=0, padx=4, pady=4, sticky='ew')

        button_frame2 = ttk.Frame(frame)
        button_frame2.grid(column=0, row=2, columnspan=2, sticky='ew', pady=(4, 0))
        for col in range(4):
            button_frame2.columnconfigure(col, weight=1)

        cycle_frame = ttk.Frame(button_frame2)
        cycle_frame.grid(column=0, row=0, padx=4, pady=4, sticky='w')
        ttk.Label(cycle_frame, text="Ciclos:").pack(side='left')
        ttk.Spinbox(cycle_frame, from_=1, to=999, width=8, textvariable=self.sequence_repeats_var).pack(side='left', padx=(4, 0))
        ttk.Button(button_frame2, text="Iniciar", width=16, command=self.start_sequence).grid(column=1, row=0, padx=4, pady=4, sticky='ew')
        ttk.Button(button_frame2, text="Detener", width=16, command=self.stop_sequence).grid(column=2, row=0, padx=4, pady=4, sticky='ew')
        ttk.Label(button_frame2, text="", width=1).grid(column=3, row=0)

        indicator_frame = tk.Frame(frame, bg="#eaf4ff", bd=0, highlightthickness=0)
        indicator_frame.grid(column=0, row=3, columnspan=2, sticky='ew', pady=(20, 0))
        for i, spec in enumerate(self.relay_specs):
            indicator_frame.columnconfigure(i, weight=1)
            cell = tk.Frame(indicator_frame, bg="#eaf4ff", bd=0, highlightthickness=0)
            cell.grid(column=i, row=0, padx=6, pady=(10, 0), sticky='n')
            circle_canvas = tk.Canvas(cell, width=84, height=84, borderwidth=0, highlightthickness=0, bg="#eaf4ff", relief='flat')
            circle_canvas.pack()
            glow_id = circle_canvas.create_oval(0, 0, 84, 84, fill='#bfffcf', outline='', state='hidden')
            oval_id = circle_canvas.create_oval(3, 3, 81, 81, fill='', outline='#4d7fbf', width=3)
            label_text = spec["label"]
            text_id = circle_canvas.create_text(42, 42, text=label_text, fill='black', justify='center', anchor='center', font=('Segoe UI Semibold', 8, 'bold'), width=70)
            self.relay_indicators[i] = (circle_canvas, glow_id, oval_id, text_id)

    def _refresh_execution_sequence_view(self):
        self.execution_sequence_listbox.delete(0, tk.END)
        for idx in range(self.sequence_listbox.size()):
            self.execution_sequence_listbox.insert(tk.END, self.sequence_listbox.get(idx))
        self.execution_sequence_listbox.selection_clear(0, tk.END)

    def _set_execution_highlight(self, index):
        self.execution_sequence_listbox.selection_clear(0, tk.END)
        if 0 <= index < self.execution_sequence_listbox.size():
            self.execution_sequence_listbox.selection_set(index)
            self.execution_sequence_listbox.see(index)

    def _set_execution_status(self, phase, current_step, step_index, repeat_index, total_repeats, remaining_time, progress_percent):
        self.execution_phase_var.set(phase)
        self.execution_current_step_var.set(current_step)
        self.execution_repeat_var.set(f"{repeat_index} / {total_repeats}")
        self.execution_time_remaining_var.set(remaining_time)
        self.execution_progress_var.set(progress_percent)

    def _clear_execution_status(self):
        self.execution_phase_var.set("Detenido")
        self.execution_current_step_var.set("No hay ejecución activa")
        self.execution_repeat_var.set("0 / 0")
        self.execution_time_remaining_var.set("00:00.0")
        self.execution_progress_var.set(0.0)
        self.execution_sequence_listbox.selection_clear(0, tk.END)

    def _prepare_activity_log(self):
        now = datetime.datetime.now()
        month_stamp = now.strftime('%Y_%m')
        self.activity_log_path = os.path.join(LOG_DIR, f"Registro de prueba_{month_stamp}.csv")
        if not os.path.exists(self.activity_log_path):
            with open(self.activity_log_path, 'w', newline='', encoding='utf-8') as handle:
                writer = csv.writer(handle)
                writer.writerow(['Fecha y hora', 'Control', 'Voltaje', 'Corriente', 'Lectura A0', 'Tiempo activo'])
        self.log(f"Archivo de log activo: {self.activity_log_path}")

    def _append_activity_log(self, relay_label, duration_seconds, a0_value):
        if not self.activity_log_path:
            self._prepare_activity_log()
        voltage = self.bk_voltage_var.get() if hasattr(self, 'bk_voltage_var') else ''
        current = self.bk_current_var.get() if hasattr(self, 'bk_current_var') else ''
        row = [
            timestamp(),
            relay_label,
            f"{voltage}",
            f"{current}",
            a0_value if a0_value else 'N/A',
            f"{duration_seconds:.3f}"
        ]
        with open(self.activity_log_path, 'a', newline='', encoding='utf-8') as handle:
            writer = csv.writer(handle)
            writer.writerow(row)
        self.root.after(0, lambda: self._add_activity_row(row))

    def _add_activity_row(self, row):
        if hasattr(self, 'activity_tree') and self.activity_tree:
            self.activity_tree.insert('', tk.END, values=row)

    def _clear_activity_tree(self):
        for item in self.activity_tree.get_children():
            self.activity_tree.delete(item)

    def _load_sequences_from_file(self, path=None):
        """Carga todas las secuencias guardadas del archivo JSON"""
        path = path or self.sequence_file_path
        if not os.path.exists(path):
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as exc:
            self.log(f"Error al cargar secuencias: {exc}")
            return {}

        if isinstance(data, dict):
            # Support legacy single-sequence export format
            if "pasos" in data:
                name = data.get("nombre", "secuencia1")
                return {
                    name: {
                        "pasos": data["pasos"],
                        "fecha_creacion": data.get("fecha_creacion", timestamp()),
                        "ciclos": data.get("ciclos", 1),
                        "delay": data.get("delay", 1.0),
                        "duracion": data.get("duracion", 1.0),
                    }
                }
            return data

        self.log(f"Formato de secuencias no válido en {path}")
        return {}

    def _save_sequences_to_file(self, sequences_dict, path=None):
        """Guarda todas las secuencias en el archivo JSON."""
        path = path or self.sequence_file_path
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(sequences_dict, f, indent=2, ensure_ascii=False)
            self.log(f"Secuencias guardadas en {path}")
        except Exception as exc:
            self.log(f"Error al guardar secuencias: {exc}")

    def _get_next_sequence_name(self):
        """Obtiene el siguiente nombre disponible (secuencia1, secuencia2, etc)"""
        sequences = self._load_sequences_from_file()
        counter = 1
        while f"secuencia{counter}" in sequences:
            counter += 1
        return f"secuencia{counter}"

    def _save_current_sequence(self, name, path=None):
        """Guarda la secuencia actual con el nombre especificado en el JSON compartido."""
        steps = [self.sequence_listbox.get(i) for i in range(self.sequence_listbox.size())]
        if not steps:
            messagebox.showwarning("Secuencia vacía", "Agrega al menos un paso a la secuencia antes de guardar")
            return False

        target_path = path or self.sequence_file_path
        sequences = self._load_sequences_from_file(target_path)
        if name in sequences:
            if not messagebox.askyesno("Sobrescribir secuencia", f"La secuencia '{name}' ya existe. ¿Deseas sobrescribirla?"):
                return False

        sequences[name] = {
            "pasos": steps,
            "fecha_creacion": timestamp(),
            "ciclos": int(self.sequence_repeats_var.get()) if hasattr(self, 'sequence_repeats_var') else 1,
            "delay": float(self.sequence_delay_var.get()),
            "duracion": float(self.sequence_step_active_var.get())
        }
        self._save_sequences_to_file(sequences, target_path)
        self.log(f"Secuencia '{name}' guardada")
        return True

    def _load_sequence(self, name):
        """Carga una secuencia guardada desde el JSON compartido."""
        sequences = self._load_sequences_from_file()
        if name not in sequences:
            messagebox.showerror("Error", f"Secuencia '{name}' no encontrada")
            return False

        entry = sequences[name]
        steps = entry.get("pasos", [])
        ciclos = entry.get("ciclos", 1)
        delay = entry.get("delay", 1.0)
        duration = entry.get("duracion", 1.0)

        self.sequence_listbox.delete(0, tk.END)
        for step in steps:
            self.sequence_listbox.insert(tk.END, step)
        self.sequence_repeats_var.set(ciclos)
        self.sequence_delay_var.set(delay)
        self.sequence_step_active_var.set(duration)
        self.log(f"Secuencia '{name}' cargada")
        self._update_sequence_duration()
        return True

    def _build_connection_panel(self, parent):
        frame = ttk.Labelframe(parent, text="Conexiones")
        frame.pack(fill='x', pady=6)

        ttk.Label(frame, text="Puertos seriales:").grid(column=0, row=0, sticky='w')
        self.port_combo = ttk.Combobox(frame, width=35, values=self.controller.list_serial_ports())
        self.port_combo.grid(column=1, row=0, padx=4, pady=4)

        refresh_btn = ttk.Button(frame, text="Actualizar puertos", command=self.refresh_ports)
        refresh_btn.grid(column=2, row=0, padx=4)

        ttk.Label(frame, text="Baudrate BK:").grid(column=0, row=1, sticky='w')
        self.bk_baud_var = tk.StringVar(value="9600")
        ttk.Entry(frame, width=10, textvariable=self.bk_baud_var).grid(column=1, row=1, padx=4, pady=4, sticky='w')

        self.connect_arduino_btn = ttk.Button(frame, text="Conectar Control", command=self.connect_arduino)
        self.connect_arduino_btn.grid(column=0, row=2, padx=4, pady=4)
        self.connect_bk_btn = ttk.Button(frame, text="Conectar BK", command=self.connect_bk)
        self.connect_bk_btn.grid(column=1, row=2, padx=4, pady=4)
        self.disconnect_btn = ttk.Button(frame, text="Desconectar todo", command=self.disconnect_all)
        self.disconnect_btn.grid(column=2, row=2, padx=4, pady=4)

    def _build_arduino_controls(self, parent):
        frame = ttk.Labelframe(parent, text="Control")
        frame.pack(fill='x', pady=6)

        self.relay_buttons = []
        relay_frame = ttk.Frame(frame)
        relay_frame.grid(column=0, row=0, columnspan=4, padx=4, pady=4, sticky='w')
        # Layout buttons in a grid so added buttons remain visible (max 5 per row)
        max_per_row = 5
        for i, spec in enumerate(self.relay_specs):
            col = i % max_per_row
            row = i // max_per_row
            relay_box = ttk.Frame(relay_frame)
            relay_box.grid(column=col, row=row, padx=6, pady=2, sticky='w')
            ttk.Label(relay_box, text=spec["label"]).pack(anchor='center')
            if spec["pair"]:
                button = ttk.Button(relay_box, text="Off", width=12, command=lambda relays=spec["relay"], index=spec["index"]: self.toggle_relay_pair(relays, index))
            else:
                button = ttk.Button(relay_box, text="Off", width=12, command=lambda relay=spec["relay"], index=spec["index"]: self.toggle_relay(relay, index))
            button.configure(style='Off.TButton')
            button.pack(pady=(2, 0))
            self.relay_buttons.append(button)

        ttk.Label(frame, text="PWM pin:").grid(column=0, row=1, padx=4, pady=4, sticky='e')
        self.pwm_pin_var = tk.StringVar(value="3")
        ttk.Entry(frame, width=6, textvariable=self.pwm_pin_var).grid(column=1, row=1, padx=4)
        self.pwm_value_var = tk.IntVar(value=128)
        ttk.Scale(frame, from_=0, to=255, variable=self.pwm_value_var, orient='horizontal', length=200).grid(column=2, row=1, padx=4)
        ttk.Button(frame, text="Enviar PWM", command=self.send_pwm).grid(column=3, row=1, padx=4)

        ttk.Label(frame, text="Valor medido:").grid(column=0, row=2, padx=4, pady=4, sticky='e')
        ttk.Button(frame, text="Leer", command=lambda: self.run_thread(self.read_sensor, 0)).grid(column=1, row=2, padx=4)
        self.sensor_value_label = ttk.Label(frame, text="---")
        self.sensor_value_label.grid(column=2, row=2, padx=4, sticky='w')
        ttk.Button(frame, text="Ir a Secuencias", command=lambda: self.notebook.select(self.sequence_tab)).grid(column=3, row=2, padx=4)

    def _build_bk_controls(self, parent):
        frame = ttk.Labelframe(parent, text="Control BK Precision")
        frame.pack(fill='x', pady=6)

        ttk.Label(frame, text="Voltaje (V):").grid(column=0, row=0, padx=4, pady=4, sticky='e')
        self.bk_voltage_var = tk.DoubleVar(value=5.0)
        ttk.Entry(frame, width=8, textvariable=self.bk_voltage_var).grid(column=1, row=0, padx=4)

        ttk.Label(frame, text="Corriente (A):").grid(column=2, row=0, padx=4, pady=4, sticky='e')
        self.bk_current_var = tk.DoubleVar(value=0.5)
        ttk.Entry(frame, width=8, textvariable=self.bk_current_var).grid(column=3, row=0, padx=4)

        ttk.Button(frame, text="Configurar fuente", command=self.configure_bk).grid(column=4, row=0, padx=4)

        ttk.Button(frame, text="Encender salida", command=lambda: self.run_thread(self.set_bk_output, True)).grid(column=0, row=1, padx=4, pady=4)
        ttk.Button(frame, text="Apagar salida", command=lambda: self.run_thread(self.set_bk_output, False)).grid(column=1, row=1, padx=4, pady=4)

        ttk.Button(frame, text="Medir voltaje", command=lambda: self.run_thread(self.query_bk, "MEAS:VOLT?")).grid(column=2, row=1, padx=4)
        ttk.Button(frame, text="Medir corriente", command=lambda: self.run_thread(self.query_bk, "MEAS:CURR?")).grid(column=3, row=1, padx=4)

        ttk.Label(frame, text="Voltaje medido:").grid(column=0, row=2, padx=4, pady=4, sticky='w')
        self.bk_voltage_label = ttk.Label(frame, text="--- V")
        self.bk_voltage_label.grid(column=1, row=2, sticky='w')

        ttk.Label(frame, text="Corriente medida:").grid(column=2, row=2, padx=4, pady=4, sticky='w')
        self.bk_current_label = ttk.Label(frame, text="--- A")
        self.bk_current_label.grid(column=3, row=2, sticky='w')

        ttk.Label(frame, text="Estado salida:").grid(column=0, row=3, padx=4, pady=8, sticky='w')
        self.bk_output_state = ttk.Label(frame, text="Desconocido")
        self.bk_output_state.grid(column=1, row=3, sticky='w')

        status_frame = ttk.Labelframe(parent, text="Mensajes de estado")
        status_frame.pack(fill='both', expand=True, pady=6)
        self.control_log_text = tk.Text(status_frame, wrap='none', height=10)
        self.control_log_text.pack(fill='both', expand=True, padx=4, pady=4)
        status_btn_frame = ttk.Frame(status_frame)
        status_btn_frame.pack(fill='x', pady=(0, 4))
        ttk.Button(status_btn_frame, text="Limpiar mensajes", command=lambda: self.control_log_text.delete('1.0', tk.END)).pack(side='left', padx=4)

    def _build_log_panel(self, parent):
        frame = ttk.Frame(parent, padding=12)
        frame.pack(fill='both', expand=True)

        ttk.Label(frame, text="Registro de prueba", font=('Segoe UI Semibold', 12)).pack(anchor='w', pady=(0, 8))

        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill='both', expand=True)

        self.activity_tree = ttk.Treeview(
            tree_frame,
            columns=('timestamp', 'control', 'voltage', 'current', 'a0', 'active_time'),
            show='headings',
            selectmode='browse'
        )
        self.activity_tree.heading('timestamp', text='Fecha y hora')
        self.activity_tree.heading('control', text='Control')
        self.activity_tree.heading('voltage', text='Voltaje')
        self.activity_tree.heading('current', text='Corriente')
        self.activity_tree.heading('a0', text='Valor medido')
        self.activity_tree.heading('active_time', text='Tiempo activo')

        self.activity_tree.column('timestamp', width=180, minwidth=140, anchor='center', stretch=True)
        self.activity_tree.column('control', width=160, minwidth=120, anchor='center', stretch=True)
        self.activity_tree.column('voltage', width=120, minwidth=100, anchor='center', stretch=False)
        self.activity_tree.column('current', width=120, minwidth=100, anchor='center', stretch=False)
        self.activity_tree.column('a0', width=120, minwidth=100, anchor='center', stretch=False)
        self.activity_tree.column('active_time', width=120, minwidth=100, anchor='center', stretch=False)

        self.activity_tree.pack(fill='both', expand=True, side='top')
        tree_vscroll = ttk.Scrollbar(tree_frame, orient='vertical', command=self.activity_tree.yview)
        tree_vscroll.pack(fill='y', side='right')
        tree_hscroll = ttk.Scrollbar(tree_frame, orient='horizontal', command=self.activity_tree.xview)
        tree_hscroll.pack(fill='x', side='bottom')
        self.activity_tree.configure(yscrollcommand=tree_vscroll.set, xscrollcommand=tree_hscroll.set)

        button_frame = ttk.Frame(frame)
        button_frame.pack(fill='x', pady=4)
        ttk.Button(button_frame, text="Guardar registro", command=self.save_log).pack(side='left', padx=4)
        ttk.Button(button_frame, text="Cargar registro", command=self.load_log).pack(side='left', padx=4)
        ttk.Button(button_frame, text="Limpiar registro", command=self._clear_activity_tree).pack(side='left', padx=4)

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=8)

        status_frame = ttk.Labelframe(frame, text="Mensajes de estado")
        status_frame.pack(fill='both', expand=True, pady=4)
        self.log_text = tk.Text(status_frame, wrap='none', height=10)
        self.log_text.pack(fill='both', expand=True, padx=4, pady=4)
        status_btn_frame = ttk.Frame(status_frame)
        status_btn_frame.pack(fill='x', pady=(0, 4))
        ttk.Button(status_btn_frame, text="Limpiar mensajes", command=lambda: self.log_text.delete('1.0', tk.END)).pack(side='left', padx=4)

    def enqueue_log(self, message):
        self.log_queue.put(message)

    def _schedule_log_pump(self):
        while not self.log_queue.empty():
            self.log_text.insert(tk.END, self.log_queue.get() + "\n")
            self.log_text.see(tk.END)
        self.root.after(200, self._schedule_log_pump)

    def refresh_ports(self):
        self.port_combo['values'] = self.controller.list_serial_ports()
        self.log(f"Puertos detectados: {self.port_combo['values']}")

    def connect_arduino(self):
        port = self.port_combo.get()
        if not port:
            messagebox.showwarning("Puerto vacío", "Selecciona un puerto serial para modulo de Control")
            return
        self.run_thread(self.controller.connect_arduino, port)

    def connect_bk(self):
        port = self.port_combo.get()
        if not port:
            messagebox.showwarning("Puerto vacío", "Selecciona un puerto serial para la fuente BK")
            return
        try:
            baud = int(self.bk_baud_var.get())
        except ValueError:
            messagebox.showerror("Baudrate inválido", "Ingresa un número válido para el baudrate")
            return
        self.run_thread(self.controller.connect_bk, port, baud)

    def disconnect_all(self):
        self.run_thread(self.controller.disconnect_arduino)
        self.run_thread(self.controller.disconnect_bk)

    def control_relay(self, relay, state):
        # Envía el comando de cambio de estado de relé al controlador Arduino.
        self.controller.control_relay(relay, state)

    def control_relays(self, relays, state):
        # Envía el mismo comando a múltiples relés conectados.
        for relay in relays:
            self.controller.control_relay(relay, state)

    def _spec_relays(self, spec):
        # Normaliza una especificación de relé para aceptar un valor simple o una lista.
        return spec['relay'] if isinstance(spec['relay'], list) else [spec['relay']]

    def _update_relay_button(self, index, state, relays=None):
        # Actualiza visualmente el botón del relé en la UI y cambia los indicadores.
        if index < 0 or index >= len(self.relay_buttons):
            return

        self.relay_buttons[index].config(text="On" if state else "Off")
        self.relay_buttons[index].configure(style='On.TButton' if state else 'Off.TButton')

        if relays is None:
            if index >= len(self.relay_specs):
                return
            spec = self.relay_specs[index]
            relays = self._spec_relays(spec)

        self._update_relay_indicator(index, state)

    def _set_relay_physical_state(self, relay_number, state):
        # Guarda el estado real del relé físico para que varios botones compartidos no se desfasen.
        self.relay_state[f"relay_{relay_number}"] = state

    def _spec_is_active(self, spec):
        # Un botón emparejado debe mostrarse activo si cualquiera de sus relés físicos está activo.
        return any(self._is_relay_active(relay) for relay in self._spec_relays(spec))

    def _sync_shared_relay_buttons(self, relay_number):
        # Propaga el cambio a todos los botones que comparten el mismo relé físico.
        for index, spec in enumerate(self.relay_specs):
            if relay_number in self._spec_relays(spec):
                self._update_relay_button(index, self._spec_is_active(spec), self._spec_relays(spec))

    def _is_relay_active(self, relay_number):
        # Un relé físico puede aparecer en más de un botón; el indicador debe encenderse si cualquiera de ellos está activo.
        if self.relay_state.get(f"relay_{relay_number}", False):
            return True
        for spec in self.relay_specs:
            if relay_number in self._spec_relays(spec) and self.relay_state.get(spec['index'], False):
                return True
        return False

    def _update_relay_indicator(self, relay_number, state=None):
        # Cambia el color del indicador físico del relé.
        if state is None:
            state = self._is_relay_active(relay_number)

        indicator = self.relay_indicators.get(relay_number)
        if indicator:
            canvas, glow_id, oval_id, text_id = indicator
            if state:
                canvas.itemconfigure(glow_id, state='normal')
                canvas.itemconfigure(oval_id, fill='#7dff9b', outline='#2aa84a', width=2)
            else:
                canvas.itemconfigure(glow_id, state='hidden')
                canvas.itemconfigure(oval_id, fill='', outline='#4d7fbf', width=2)
            canvas.itemconfigure(text_id, fill='black', font=('Segoe UI Semibold', 8, 'bold'))

    def _start_relay_activity(self, index, spec):
        # Marca el inicio de la actividad del relé para medir duración.
        self.relay_state[index] = True
        self.relay_activation_start[index] = time.time()
        relays = self._spec_relays(spec)
        for relay in relays:
            self._set_relay_physical_state(relay, True)
        self.root.after(0, lambda idx=index: self._update_relay_button(idx, True))

    def _finish_relay_activity(self, index, spec):
        # Marca el fin de la actividad del relé y registra la duración.
        self.relay_state[index] = False
        started_at = self.relay_activation_start.pop(index, None)
        duration = round(time.time() - started_at, 3) if started_at is not None else 0.0
        a0_value = self.read_sensor_value(0)
        self._append_activity_log(spec['label'], duration, a0_value)
        relays = self._spec_relays(spec)
        for relay in relays:
            self._set_relay_physical_state(relay, False)
        self.root.after(0, lambda idx=index: self._update_relay_button(idx, False))

    def toggle_relay(self, relay, index):
        # Cambia el estado de un relé individual cuando el usuario pulsa el botón.
        if index >= len(self.relay_specs):
            return

        new_state = not self.relay_state.get(index, False)
        state = "ON" if new_state else "OFF"
        spec = self.relay_specs[index]

        self.run_thread(self.control_relay, relay, state)
        if new_state:
            self._start_relay_activity(index, spec)
        else:
            self._finish_relay_activity(index, spec)

    def toggle_relay_pair(self, relays, index):
        # Cambia el estado de un grupo de relés emparejados (por ejemplo, luces de frenado).
        if index >= len(self.relay_specs):
            return

        new_state = not self.relay_state.get(index, False)
        state = "ON" if new_state else "OFF"
        spec = self.relay_specs[index]

        self.run_thread(self.control_relays, relays, state)
        if new_state:
            self._start_relay_activity(index, spec)
        else:
            self._finish_relay_activity(index, spec)

    def _relay_spec_by_label(self, label):
        # Busca la definición de relé según la etiqueta mostrada en la UI.
        for spec in self.relay_specs:
            if spec['label'] == label:
                return spec
        raise KeyError(f"No se encontró el paso {label}")

    def _build_sequence_window(self, parent): 
        # Crea la interfaz de la ventana de secuencias con opciones de edición y ejecución.
        frame = ttk.Frame(parent, padding=12)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        top_frame = ttk.Frame(frame)
        top_frame.grid(column=0, row=0, columnspan=2, sticky='nsew')
        top_frame.columnconfigure(0, weight=1)
        top_frame.columnconfigure(1, weight=1)

        left_panel = ttk.Labelframe(top_frame, text="Pasos disponibles")
        left_panel.grid(column=0, row=0, sticky='nsew', padx=(0, 4), pady=2)
        left_panel.columnconfigure(0, weight=1)

        self.sequence_relay_listbox = tk.Listbox(left_panel, selectmode='extended', height=12, exportselection=False)
        self.sequence_relay_listbox.grid(column=0, row=0, sticky='nsew', padx=4, pady=4)
        for spec in self.relay_specs:
            self.sequence_relay_listbox.insert(tk.END, spec['label'])

        ttk.Button(left_panel, text="Agregar paso", command=self.add_to_sequence).grid(column=0, row=1, padx=4, pady=4, sticky='w')
        ttk.Label(left_panel, text="Ctrl+clic o Shift+clic para varios").grid(column=0, row=2, padx=4, pady=(0, 4), sticky='w')

        right_panel = ttk.Labelframe(top_frame, text="Configuración de fuente de poder")
        right_panel.grid(column=1, row=0, sticky='nsew', padx=(4, 0), pady=2)
        right_panel.columnconfigure(1, weight=1)

        ttk.Label(right_panel, text="Tipo de paso:").grid(column=0, row=0, padx=4, pady=4, sticky='w')
        self.sequence_step_type_var = tk.StringVar(value="Paso")
        self.sequence_step_type_combo = ttk.Combobox(
            right_panel,
            width=14,
            state='readonly',
            values=['Paso', 'Voltaje de fuente de poder', 'Espera'],
            textvariable=self.sequence_step_type_var
        )
        self.sequence_step_type_combo.grid(column=1, row=0, padx=4, pady=4, sticky='ew')
        self.sequence_step_type_combo.bind('<<ComboboxSelected>>', lambda e: self._on_sequence_step_type_changed())

        ttk.Label(right_panel, text="Voltaje (V):").grid(column=0, row=1, padx=4, pady=4, sticky='w')
        self.sequence_bk_voltage_var = tk.DoubleVar(value=5.0)
        self.sequence_bk_voltage_entry = ttk.Entry(right_panel, width=12, textvariable=self.sequence_bk_voltage_var)
        self.sequence_bk_voltage_entry.grid(column=1, row=1, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Corriente (A):").grid(column=0, row=2, padx=4, pady=4, sticky='w')
        self.sequence_bk_current_var = tk.DoubleVar(value=0.5)
        self.sequence_bk_current_entry = ttk.Entry(right_panel, width=12, textvariable=self.sequence_bk_current_var)
        self.sequence_bk_current_entry.grid(column=1, row=2, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Duración espera (s):").grid(column=0, row=3, padx=4, pady=4, sticky='w')
        self.sequence_wait_duration_var.trace_add('write', lambda *args: self._update_sequence_duration())
        self.sequence_wait_duration_spin = ttk.Spinbox(right_panel, from_=0.1, to=3600.0, increment=0.1, width=12, textvariable=self.sequence_wait_duration_var)
        self.sequence_wait_duration_spin.grid(column=1, row=3, padx=4, pady=4, sticky='w')

        ttk.Label(right_panel, text="Nota:").grid(column=0, row=4, padx=4, pady=(12, 4), sticky='nw')
        ttk.Label(right_panel, text="El paso BK ajusta la fuente sin apagar pasos.", wraplength=180).grid(column=1, row=4, padx=4, pady=(12, 4), sticky='w')

        self._on_sequence_step_type_changed()

        timing_frame = ttk.Frame(frame)
        timing_frame.grid(column=0, row=1, columnspan=2, sticky='ew', pady=(12, 0))
        for col in range(6):
            timing_frame.columnconfigure(col, weight=1)

        ttk.Label(timing_frame, text="Duración paso (s):").grid(column=0, row=0, padx=4, pady=4, sticky='e')
        self.sequence_step_active_var = tk.DoubleVar(value=1.0)
        self.sequence_step_active_var.trace_add('write', lambda *args: self._update_sequence_duration())
        ttk.Spinbox(timing_frame, from_=0.0, to=20.0, increment=0.1, width=8, textvariable=self.sequence_step_active_var).grid(column=1, row=0, padx=4, pady=4, sticky='w')

        ttk.Label(timing_frame, text="Retraso entre pasos (s):").grid(column=2, row=0, padx=4, pady=4, sticky='e')
        self.sequence_delay_var = tk.DoubleVar(value=0.5)
        self.sequence_delay_var.trace_add('write', lambda *args: self._update_sequence_duration())
        ttk.Spinbox(timing_frame, from_=0.0, to=20.0, increment=0.1, width=8, textvariable=self.sequence_delay_var).grid(column=3, row=0, padx=4, pady=4, sticky='w')

        ttk.Label(timing_frame, text="Ciclos:").grid(column=4, row=0, padx=4, pady=4, sticky='e')
        if not hasattr(self, 'sequence_repeats_var') or self.sequence_repeats_var is None:
            self.sequence_repeats_var = tk.IntVar(value=1)
        elif str(self.sequence_repeats_var.get()).strip() == "":
            self.sequence_repeats_var.set(1)
        self.sequence_repeats_var.trace_add('write', lambda *args: self._update_sequence_duration())
        ttk.Spinbox(timing_frame, from_=1, to=999, increment=1, width=8, textvariable=self.sequence_repeats_var).grid(column=5, row=0, padx=4, pady=4, sticky='w')

        ttk.Label(frame, text="Secuencia actual:").grid(column=0, row=2, columnspan=2, padx=4, pady=(12, 4), sticky='w')
        listbox_frame = ttk.Frame(frame)
        listbox_frame.grid(column=0, row=3, columnspan=2, padx=4, pady=4, sticky='nsew')
        listbox_frame.columnconfigure(0, weight=1)
        listbox_frame.rowconfigure(0, weight=1)

        self.sequence_listbox = tk.Listbox(listbox_frame, width=60, height=14, font=('Segoe UI', 10), activestyle='none')
        self.sequence_listbox.grid(column=0, row=0, sticky='nsew')
        self.sequence_scrollbar = ttk.Scrollbar(listbox_frame, orient='vertical', command=self.sequence_listbox.yview)
        self.sequence_scrollbar.grid(column=1, row=0, sticky='ns')
        self.sequence_listbox.configure(yscrollcommand=self.sequence_scrollbar.set)

        frame.rowconfigure(3, weight=1)

        button_row = ttk.Frame(frame)
        button_row.grid(column=0, row=4, columnspan=2, sticky='ew', padx=4, pady=4)
        button_row.columnconfigure(0, weight=1)
        button_row.columnconfigure(1, weight=1)
        ttk.Button(button_row, text="Quitar", command=self.remove_selected_sequence_item).grid(column=0, row=0, padx=4, sticky='w')
        ttk.Button(button_row, text="Limpiar", command=self.clear_sequence).grid(column=1, row=0, padx=4, sticky='e')

        file_row = ttk.Frame(frame)
        file_row.grid(column=0, row=5, columnspan=2, sticky='ew', padx=4, pady=4)
        file_row.columnconfigure(0, weight=1)
        file_row.columnconfigure(1, weight=1)
        file_row.columnconfigure(2, weight=1)
        file_row.columnconfigure(3, weight=1)
        file_row.columnconfigure(4, weight=1)
        ttk.Button(file_row, text="Guardar archivo", command=self.save_sequences_file_as).grid(column=0, row=0, padx=2, sticky='ew')
        ttk.Button(file_row, text="Cargar", command=self.load_selected_sequence).grid(column=1, row=0, padx=2, sticky='ew')
        ttk.Button(file_row, text="Abrir archivo", command=self.load_sequence_from_file).grid(column=2, row=0, padx=2, sticky='ew')
        ttk.Button(file_row, text="Eliminar", command=self.delete_selected_sequence).grid(column=3, row=0, padx=2, sticky='ew')
        ttk.Button(file_row, text="Refrescar", command=self.refresh_saved_sequences_combo).grid(column=4, row=0, padx=2, sticky='ew')
        self.sequence_file_label = ttk.Label(frame, text=f"Archivo actual: {os.path.basename(self.sequence_file_path)}")
        self.sequence_file_label.grid(column=0, row=6, columnspan=2, padx=4, pady=4, sticky='w')

        name_row = ttk.Frame(frame)
        name_row.grid(column=0, row=6, columnspan=2, sticky='ew', padx=4, pady=4)
        ttk.Label(name_row, text="Nombre secuencia:").pack(side='left')
        self.sequence_name_var = tk.StringVar()
        ttk.Entry(name_row, width=24, textvariable=self.sequence_name_var).pack(side='left', padx=(4, 4))
        ttk.Button(name_row, text="Guardar", command=self.save_current_sequence).pack(side='left', padx=4)

        load_row = ttk.Frame(frame)
        load_row.grid(column=0, row=7, columnspan=2, sticky='ew', padx=4, pady=4)
        ttk.Label(load_row, text="Cargar secuencia:").pack(side='left')
        self.saved_sequences_combo = ttk.Combobox(load_row, width=24, state='readonly')
        self.saved_sequences_combo.pack(side='left', padx=(4, 4))
        ttk.Button(load_row, text="Cargar", command=self.load_selected_sequence).pack(side='left', padx=4)
        self.refresh_saved_sequences_combo()

        ttk.Separator(frame, orient='horizontal').grid(column=0, row=8, columnspan=2, sticky='ew', padx=4, pady=8)

        control_row = ttk.Frame(frame)
        control_row.grid(column=0, row=9, columnspan=2, sticky='ew', padx=4, pady=4)
        ttk.Button(control_row, text="Iniciar", command=self.start_sequence).pack(side='left', padx=4)
        ttk.Button(control_row, text="Detener", command=self.stop_sequence).pack(side='left', padx=4)
        self.sequence_duration_label = ttk.Label(control_row, text="Duración total estimada: 0.00 s")
        self.sequence_duration_label.pack(side='right')

    def add_to_sequence(self):
        # Agrega un paso a la secuencia según el tipo seleccionado.
        step_type = self.sequence_step_type_var.get()
        if step_type == 'Paso':
            selected = self.sequence_relay_listbox.curselection()
            if not selected:
                messagebox.showwarning("Selección vacía", "Selecciona al menos un paso para agregar a la secuencia")
                return
            labels = [self.sequence_relay_listbox.get(i) for i in selected]
            step_label = ' + '.join(labels)
        elif step_type == 'Voltaje de fuente de poder':
            try:
                voltage = float(self.sequence_bk_voltage_var.get())
                current = float(self.sequence_bk_current_var.get())
            except (ValueError, tk.TclError):
                messagebox.showerror("Valor inválido", "Ingresa valores numéricos válidos para voltaje y corriente BK")
                return
            step_label = f"BK SET V={voltage:.1f} I={current:.2f}"
        else:
            try:
                wait_seconds = max(0.1, float(self.sequence_wait_duration_var.get()))
            except (ValueError, tk.TclError):
                messagebox.showerror("Valor inválido", "Ingresa una duración válida para el paso de espera")
                return
            step_label = f"Espera: {wait_seconds:.1f} s"

        self.sequence_listbox.insert(tk.END, step_label)
        self._update_sequence_duration()

    def _on_sequence_step_type_changed(self):
        step_type = self.sequence_step_type_var.get()
        if step_type == 'Paso':
            self.sequence_relay_listbox.configure(state='normal')
            self.sequence_bk_voltage_entry.configure(state='disabled')
            self.sequence_bk_current_entry.configure(state='disabled')
            self.sequence_wait_duration_spin.configure(state='disabled')
        elif step_type == 'Voltaje de fuente de poder':
            self.sequence_relay_listbox.configure(state='disabled')
            self.sequence_bk_voltage_entry.configure(state='normal')
            self.sequence_bk_current_entry.configure(state='normal')
            self.sequence_wait_duration_spin.configure(state='disabled')
        else:
            self.sequence_relay_listbox.configure(state='disabled')
            self.sequence_bk_voltage_entry.configure(state='disabled')
            self.sequence_bk_current_entry.configure(state='disabled')
            self.sequence_wait_duration_spin.configure(state='normal')

    def remove_selected_sequence_item(self):
        # Elimina el paso seleccionado de la secuencia.
        selection = self.sequence_listbox.curselection()
        if not selection:
            return
        self.sequence_listbox.delete(selection[0])
        self._update_sequence_duration()

    def clear_sequence(self):
        # Borra todos los pasos de la secuencia actual.
        self.sequence_listbox.delete(0, tk.END)
        self._update_sequence_duration()

    def refresh_saved_sequences_combo(self):
        """Actualiza el combo box con las secuencias guardadas en el JSON actual."""
        sequences = self._load_sequences_from_file()
        sequence_names = list(sequences.keys())
        self.saved_sequences_combo['values'] = sequence_names
        if hasattr(self, 'execution_saved_sequences_combo'):
            self.execution_saved_sequences_combo['values'] = sequence_names
        if sequence_names:
            self.saved_sequences_combo.set(sequence_names[0])
            if hasattr(self, 'execution_saved_sequences_combo'):
                self.execution_saved_sequences_combo.set(sequence_names[0])
        else:
            self.saved_sequences_combo.set("")
            if hasattr(self, 'execution_saved_sequences_combo'):
                self.execution_saved_sequences_combo.set("")

    def show_saved_sequence_list(self):
        sequences = self._load_sequences_from_file()
        if not sequences:
            messagebox.showinfo("Secuencias", "No hay secuencias guardadas")
            return
        names = "\n".join(sequences.keys())
        messagebox.showinfo("Lista de secuencias", names)

    def load_selected_sequence_from_execution(self):
        name = self.execution_saved_sequences_combo.get() if hasattr(self, 'execution_saved_sequences_combo') else ''
        if not name:
            messagebox.showwarning("Secuencia vacía", "Selecciona una secuencia para cargar")
            return
        if self._load_sequence(name):
            self.refresh_saved_sequences_combo()
            self._refresh_execution_sequence_view()
            self.execution_phase_var.set("Cargada")
            self.execution_current_step_var.set(f"Secuencia: {name}")
            self.execution_repeat_var.set("0 / 0")
            self.execution_time_remaining_var.set("00:00.0")
            self.execution_progress_var.set(0.0)
            self._update_sequence_duration()

    #def save_current_sequence(self):
     #   """Guarda la secuencia actual"""
     #  name = self.sequence_name_var.get().strip()
     # if not name:
     #    messagebox.showwarning("Nombre vacío", "Ingresa un nombre para la secuencia")
     #   return
     #
     #   if self._save_current_sequence(name):
     #      self.sequence_name_var.set("")
     #       self.refresh_saved_sequences_combo()

    def save_current_sequence(self):
        sequence_name = self.sequence_name_var.get().strip()

        if not sequence_name:
            messagebox.showwarning(
                "Nombre vacío",
                "Ingresa un nombre para la secuencia"
            )
            return

        if self._save_current_sequence(sequence_name):
            self.refresh_saved_sequences_combo()
            self.saved_sequences_combo.set(sequence_name)

    def save_sequences_file_as(self):
        filepath = filedialog.asksaveasfilename(
            title="Guardar archivo de secuencias",
            defaultextension='.json',
            filetypes=[('Archivos JSON', '*.json')],
            initialfile='secuencias.json'
        )
        if not filepath:
            return

        sequence_name = self.sequence_name_var.get().strip()
        if sequence_name:
            if not self._save_current_sequence(sequence_name, path=filepath):
                return
        else:
            sequences = self._load_sequences_from_file(self.sequence_file_path)
            self._save_sequences_to_file(sequences, filepath)

        self.sequence_file_path = filepath
        self._update_sequence_file_label()
        self.refresh_saved_sequences_combo()
        self.log(f"Archivo de secuencias guardado: {filepath}")

    def _update_sequence_file_label(self):
        if hasattr(self, 'sequence_file_label') and self.sequence_file_label is not None:
            self.sequence_file_label.config(text=f"Archivo actual: {os.path.basename(self.sequence_file_path)}")

    def _sequence_step_count(self):
        return self.sequence_listbox.size()

    def _sequence_total_time(self):
        try:
            repeats = max(1, int(self.sequence_repeats_var.get()))
            delay = max(0.0, float(self.sequence_delay_var.get()))
            relay_duration = max(0.0, float(self.sequence_step_active_var.get()))

            per_cycle = 0.0
            steps_count = self._sequence_step_count()
            for i in range(steps_count):
                label = self.sequence_listbox.get(i)
                parsed = self._resolve_sequence_step(label)
                if isinstance(parsed, dict) and parsed.get('type') == 'wait':
                    per_cycle += parsed.get('duration', 0.0)
                elif isinstance(parsed, dict) and parsed.get('type') == 'bk':
                    per_cycle += 0.0
                else:
                    per_cycle += relay_duration

                if i < steps_count - 1:
                    per_cycle += delay

            return repeats * per_cycle
        except Exception:
            return 0.0

    def _format_duration_hms(self, seconds):
        total_seconds = int(round(seconds))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"

    def _update_sequence_duration(self):
        total = self._sequence_total_time()
        if hasattr(self, 'sequence_duration_label') and self.sequence_duration_label is not None:
            hms = self._format_duration_hms(total)
            self.sequence_duration_label.config(text=f"Duración total estimada: {hms} ({total:.2f} s)")

    def load_selected_sequence(self):
        """Carga la secuencia seleccionada desde el combo."""
        name = self.saved_sequences_combo.get()
        if not name:
            messagebox.showwarning("Selección vacía", "Selecciona una secuencia para cargar")
            return

        if self._load_sequence(name):
            self.refresh_saved_sequences_combo()
            self._refresh_execution_sequence_view()
            self.execution_phase_var.set("Cargada")
            self.execution_current_step_var.set(f"Secuencia: {name}")
            self.execution_repeat_var.set("0 / 0")
            self.execution_time_remaining_var.set("00:00.0")
            self.execution_progress_var.set(0.0)
            self._update_sequence_duration()
            
    def load_sequence_from_file(self):
        """Carga un archivo JSON de múltiples secuencias y actualiza el selector."""
        filepath = filedialog.askopenfilename(
            title="Abrir secuencia",
            filetypes=[("Archivos JSON", "*.json")]
        )
        if not filepath:
            return

        sequences = self._load_sequences_from_file(filepath)
        if not sequences:
            messagebox.showerror("Error", "No se encontraron secuencias válidas en el archivo seleccionado")
            return

        # Cambia el archivo activo de secuencias y refresca el combo.
        self.sequence_file_path = filepath
        self._update_sequence_file_label()
        self.refresh_saved_sequences_combo()
        self._update_sequence_duration()
        self.log(f"Archivo de secuencias cargado: {filepath}")

    def delete_selected_sequence(self):
        """Elimina la secuencia seleccionada del archivo JSON."""
        name = self.saved_sequences_combo.get()
        if not name:
            messagebox.showwarning("Selección vacía", "Selecciona una secuencia para eliminar")
            return

        if messagebox.askyesno("Confirmar", f"¿Eliminar la secuencia '{name}'?"):
            sequences = self._load_sequences_from_file()
            if name in sequences:
                del sequences[name]
                self._save_sequences_to_file(sequences)
                self.log(f"Secuencia '{name}' eliminada")
                self.refresh_saved_sequences_combo()


    def start_sequence(self):
        # Inicia la ejecución de la secuencia definida en la lista con repeticiones y retraso.
        steps = [self.sequence_listbox.get(i) for i in range(self.sequence_listbox.size())]
        if not steps:
            messagebox.showwarning("Secuencia vacía", "Agrega al menos un paso a la secuencia")
            return
        if self.sequence_running:
            return

        self._refresh_execution_sequence_view()
        self._clear_execution_status()

        self.sequence_running = True
        self.sequence_stop_event = threading.Event()
        repetitions = max(1, int(self.sequence_repeats_var.get()))
        step_duration = max(0.0, float(self.sequence_step_active_var.get()))
        delay = max(0.0, float(self.sequence_delay_var.get()))
        thread = threading.Thread(target=self._run_sequence, args=(steps, repetitions, step_duration, delay), daemon=True)
        thread.start()

    def stop_sequence(self):
        # Solicita la detención de la secuencia en ejecución.
        if self.sequence_stop_event is not None:
            self.sequence_stop_event.set()
        self.sequence_running = False

    def _run_sequence(self, steps, repetitions, step_duration, delay):
        # Ejecuta los pasos de la secuencia en un hilo separado.
        total_steps = len(steps) * repetitions
        step_counter = 0
        try:
            for rep in range(1, repetitions + 1):
                if self.sequence_stop_event is not None and self.sequence_stop_event.is_set():
                    break
                for idx, label in enumerate(steps):
                    if self.sequence_stop_event is not None and self.sequence_stop_event.is_set():
                        break

                    step_counter += 1
                    progress = (step_counter - 1) / total_steps * 100 if total_steps else 0
                    self.root.after(0, lambda phase='Paso', current=label, step_index=idx, repeat_index=rep, total_repeats=repetitions, remaining='00:00.0', progress=progress: self._set_execution_status(phase, current, step_index + 1, repeat_index, total_repeats, remaining, progress))
                    self.root.after(0, lambda index=idx: self._set_execution_highlight(index))

                    parsed = self._resolve_sequence_step(label)
                    if isinstance(parsed, dict) and parsed.get('type') == 'bk':
                        self.root.after(0, lambda: self._set_execution_status('Paso BK', label, idx + 1, rep, repetitions, self._format_duration_hms(step_duration), progress))
                        self._execute_bk_step(parsed)
                    elif isinstance(parsed, dict) and parsed.get('type') == 'wait':
                        wait_duration = max(0.0, float(parsed.get('duration', 0.0)))
                        self._wait_with_countdown(wait_duration, lambda remaining: self.root.after(0, lambda: self._set_execution_status('Paso espera', label, idx + 1, rep, repetitions, remaining, progress)))
                    else:
                        for spec in parsed:
                            self._activate_sequence_step(spec)
                        self._wait_with_countdown(step_duration, lambda remaining: self.root.after(0, lambda: self._set_execution_status('Paso', label, idx + 1, rep, repetitions, remaining, progress)))
                        for spec in parsed:
                            self._deactivate_sequence_step(spec)

                    step_counter += 0
                    if delay > 0 and not (self.sequence_stop_event is not None and self.sequence_stop_event.is_set()):
                        self._wait_with_countdown(delay, lambda remaining: self.root.after(0, lambda: self._set_execution_status('Retraso', f'Siguiente: {steps[idx+1] if idx + 1 < len(steps) else "Fin de ciclo"}', idx + 1, rep, repetitions, remaining, progress)))

            self.root.after(0, lambda: self.log("Secuencia finalizada"))
        except Exception as exc:
            self.root.after(0, lambda exc=exc: messagebox.showerror("Error en secuencia", str(exc)))
        finally:
            self.root.after(0, lambda: setattr(self, 'sequence_running', False))
            self.root.after(0, self._clear_execution_status)

    def _wait_with_countdown(self, duration, update_callback):
        start = time.time()
        while True:
            if self.sequence_stop_event is not None and self.sequence_stop_event.is_set():
                break
            elapsed = time.time() - start
            remaining = max(0.0, duration - elapsed)
            update_callback(self._format_duration_hms(remaining))
            if remaining <= 0:
                break
            time.sleep(0.1)

    def _activate_sequence_step(self, spec):
        # Enciende un relé según la especificación de la secuencia.
        self._start_relay_activity(spec['index'], spec)
        if spec['pair']:
            self.control_relays(spec['relay'], 'ON')
        else:
            self.control_relay(spec['relay'], 'ON')

    def _execute_bk_step(self, step):
        # Ejecuta un paso para configurar la fuente BK Precision.
        self.controller.set_bk_voltage_current(step['voltage'], step['current'])

    def _resolve_sequence_step(self, label):
        # Resuelve un paso de secuencia que puede contener varios relés separados por '+'.
        if label.startswith('BK SET'):
            match = re.search(r'V=([0-9]+(?:\.[0-9]+)?)\s+I=([0-9]+(?:\.[0-9]+)?)', label)
            if not match:
                raise ValueError(f"Formato BK inválido: {label}")
            voltage = float(match.group(1))
            current = float(match.group(2))
            return {'type': 'bk', 'voltage': voltage, 'current': current}

        if label.upper().startswith('ESPERA') or label.lower().startswith('espera:'):
            match = re.search(r'(?i)espera[:\s]+([0-9]+(?:\.[0-9]+)?)\s*s?', label)
            if not match:
                raise ValueError(f"Formato de espera inválido: {label}")
            return {'type': 'wait', 'duration': float(match.group(1))}

        labels = [part.strip() for part in label.split('+') if part.strip()]
        if not labels:
            raise ValueError("Paso de secuencia vacío")

        specs = []
        for lbl in labels:
            specs.append(self._relay_spec_by_label(lbl))
        return specs

    def _deactivate_sequence_step(self, spec):
        # Apaga el relé después de que el paso de la secuencia haya terminado.
        if spec['pair']:
            self.control_relays(spec['relay'], 'OFF')
        else:
            self.control_relay(spec['relay'], 'OFF')
        self._finish_relay_activity(spec['index'], spec)

    def send_pwm(self):
        # Envía el valor PWM seleccionado al Arduino.
        try:
            pin = int(self.pwm_pin_var.get())
            value = int(self.pwm_value_var.get())
        except ValueError:
            messagebox.showerror("Valor inválido", "Pin y valor PWM deben ser números")
            return
        self.run_thread(self.controller.set_pwm, pin, value)

    def read_sensor_value(self, channel):
        # Lee un valor analógico del Arduino y devuelve la respuesta cruda.
        response = self.controller.read_sensor(channel)
        if response:
            return response.strip()
        return ""

    def read_sensor(self, channel):
        # Lee un sensor y actualiza la etiqueta de la UI con el resultado.
        response = self.read_sensor_value(channel)
        if response:
            self.root.after(0, lambda value=self._format_sensor_voltage(response): self.sensor_value_label.config(text=value))
        return response

    def _format_sensor_voltage(self, response):
        # Convierte la lectura ADC cruda (0..1024) a voltios (0..5V) para mostrar en UI.
        match = re.search(r'[-+]?\d+(?:\.\d+)?', str(response))
        if not match:
            return str(response)
        try:
            raw = float(match.group(0))
        except ValueError:
            return str(response)

        raw = max(0.0, min(1024.0, raw))
        volts = (raw / 1024.0) * 5.0
        return f"{volts:.3f} V"

    def configure_bk(self):
        # Configura la fuente BK con los valores de voltaje y corriente ingresados.
        voltage = self.bk_voltage_var.get()
        current = self.bk_current_var.get()
        self.run_thread(self.controller.set_bk_voltage_current, voltage, current)

    def set_bk_output(self, enabled):
        # Activa o desactiva la salida de la fuente BK Precision.
        self.controller.set_bk_output(enabled)

    def query_bk(self, query):
        # Realiza una consulta a la fuente BK y actualiza la etiqueta correspondiente.
        response = self.controller.query_bk(query)
        if response:
            value = self.controller.parse_bk_value(response)
            if "VOLT" in query.upper():
                self.root.after(0, lambda: self.bk_voltage_label.config(text=f"{value} V"))
            elif "CURR" in query.upper():
                self.root.after(0, lambda: self.bk_current_label.config(text=f"{value} A"))

    def save_log(self):
        # Guarda el registro estructurado actual en un archivo CSV.
        filename = f"Registro de Prueba_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path = filedialog.asksaveasfilename(initialdir=LOG_DIR, initialfile=filename, defaultextension='.csv', filetypes=[('CSV files', '*.csv')])
        if path:
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['Fecha y hora', 'Control', 'Voltaje', 'Corriente', 'Lectura A0', 'Tiempo activo'])
                if hasattr(self, 'activity_tree') and self.activity_tree:
                    for item in self.activity_tree.get_children():
                        writer.writerow(self.activity_tree.item(item, 'values'))
            self.log(f"Registro guardado en {path}")

    def load_log(self):
        # Carga un archivo CSV de registro y muestra sus filas en la tabla.
        path = filedialog.askopenfilename(initialdir=LOG_DIR, defaultextension='.csv', filetypes=[('CSV files', '*.csv')])
        if not path:
            return
        try:
            with open(path, 'r', newline='', encoding='utf-8') as f:
                reader = csv.reader(f)
                headers = next(reader, None)
                self._clear_activity_tree()
                for row in reader:
                    if len(row) >= 6:
                        self.activity_tree.insert('', tk.END, values=(row[0], row[1], row[2], row[3], row[4], row[5]))
            self.log(f"Registro cargado desde {path}")
        except Exception as exc:
            self.log(f"Error al cargar registro: {exc}")
            messagebox.showerror("Error", f"No se pudo cargar el archivo de registro:\n{exc}")

    def log(self, message):
        # Envia un mensaje al widget de log a través de la cola.
        self.enqueue_log(f"[{timestamp()}] {message}")

    def run_thread(self, target, *args, **kwargs):
        # Ejecuta un objetivo en un hilo demonio para no bloquear la UI.
        thread = threading.Thread(target=self._thread_worker, args=(target, args, kwargs), daemon=True)
        thread.start()

    def _thread_worker(self, target, args, kwargs):
        # Ejecuta el objetivo del hilo y maneja excepciones para informar errores.
        try:
            target(*args, **kwargs)
        except Exception as exc:
            self.log(f"Error: {exc}")
            messagebox.showerror("Error", str(exc))


if __name__ == '__main__':
    root = tk.Tk()
    app = App(root)
    root.mainloop()
