import csv
import os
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

LOG_DIR = os.path.dirname(os.path.abspath(__file__))
SEQUENCES_FILE = os.path.join(LOG_DIR, "secuencias.json")


def timestamp():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class HardwareController:
    def __init__(self, log_callback):
        self.arduino_ser = None
        self.bk_ser = None
        self.log_callback = log_callback
        self.lock = threading.Lock()

    def log(self, message):
        self.log_callback(f"[{timestamp()}] {message}")

    def list_serial_ports(self):
        return [port.device for port in serial.tools.list_ports.comports()]

    def connect_arduino(self, port, baud=115200):
        with self.lock:
            self.disconnect_arduino()
            self.arduino_ser = serial.Serial(port, baudrate=baud, timeout=1)
            self.log(f"Arduino conectado en {port} @ {baud} bps")
            self._flush_serial(self.arduino_ser)

    def connect_bk(self, port, baud=9600):
        with self.lock:
            self.disconnect_bk()
            self.bk_ser = None
            self.log(f"Conectando BK en {port} a {baud} bps...")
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
                self.log(f"BK Precision conectado en {port} @ {baud} bps")
                self._flush_serial(self.bk_ser)
                return
            except Exception as exc:
                self.log(f"Error al conectar BK: {exc}")
                self.bk_ser = None
                raise

    def disconnect_arduino(self):
        if self.arduino_ser and self.arduino_ser.is_open:
            self.arduino_ser.close()
            self.log("Arduino desconectado")
        self.arduino_ser = None

    def disconnect_bk(self):
        if self.bk_ser and self.bk_ser.is_open:
            self.bk_ser.close()
            self.log("BK Precision desconectado")
        self.bk_ser = None

    def _flush_serial(self, ser):
        ser.reset_input_buffer()
        ser.reset_output_buffer()

    def _read_serial_response(self, ser, timeout=1.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = ser.readline().decode('utf-8', errors='ignore').strip()
            if line:
                return line
            time.sleep(0.05)
        return ""

    def send_arduino(self, command):
        with self.lock:
            if not self.arduino_ser or not self.arduino_ser.is_open:
                raise RuntimeError("Arduino no conectado")
            cmd = command.strip() + "\n"
            self.arduino_ser.write(cmd.encode('utf-8'))
            self.log(f"-> Arduino: {command}")
            response = self.arduino_ser.readline().decode('utf-8', errors='ignore').strip()
            if response:
                self.log(f"<- Arduino: {response}")
            return response

    def send_bk(self, command):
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
        return self.send_arduino(f"RELAY {relay} {state}")

    def set_pwm(self, pin, value):
        return self.send_arduino(f"PWM {pin} {value}")

    def read_sensor(self, channel):
        return self.send_arduino(f"READ A{channel}")

    def set_bk_voltage_current(self, voltage, current):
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
        output = "0" if enabled else "1"
        try:
            return self.send_bk(f"SOUT{output}")
        except Exception as exc:
            self.log(f"Error al controlar salida: {exc}")
            return ""

    def query_bk(self, query):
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
        if not response:
            return ""

        text = response.strip()
        match = re.search(r'[-+]?\d+(?:[.,]\d+)?', text)
        if match:
            return match.group(0).replace(',', '.')
        return text


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Control Arduino + BK Precision")
        self.root.geometry("900x620")

        style = ttk.Style()
        style.theme_use('clam')
        style.configure('On.TButton', background='#2ecc71', foreground='black')
        style.configure('Off.TButton', background='#bdbdbd', foreground='black')
        style.map('On.TButton', background=[('active', '#27ae60'), ('pressed', '#27ae60')])
        style.map('Off.TButton', background=[('active', '#9e9e9e'), ('pressed', '#9e9e9e')])

        self.log_queue = queue.Queue()
        self.controller = HardwareController(self.enqueue_log)
        self.sequence_running = False
        self.sequence_stop_event = None
        self.relay_activation_start = {}
        self.activity_log_path = None
        self.sequence_window = None

        self._build_ui()
        self._prepare_activity_log()
        self._schedule_log_pump()

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill='both', expand=True)

        self._build_connection_panel(main)
        self._build_arduino_controls(main)
        self._build_bk_controls(main)
        self._build_log_panel(main)

    def _prepare_activity_log(self):
        now = datetime.datetime.now()
        month_stamp = now.strftime('%Y_%m')
        self.activity_log_path = os.path.join(LOG_DIR, f"Registro de prueba_{month_stamp}.csv")
        if not os.path.exists(self.activity_log_path):
            with open(self.activity_log_path, 'w', newline='', encoding='utf-8') as handle:
                writer = csv.writer(handle)
                writer.writerow(['Fecha y hora', 'Señal activada (rele)', 'Duración activa (s)', 'Lectura en A0'])
        self.log(f"Archivo de log activo: {self.activity_log_path}")

    def _append_activity_log(self, relay_label, duration_seconds, a0_value):
        if not self.activity_log_path:
            self._prepare_activity_log()
        with open(self.activity_log_path, 'a', newline='', encoding='utf-8') as handle:
            writer = csv.writer(handle)
            writer.writerow([timestamp(), relay_label, f"{duration_seconds:.3f}", a0_value if a0_value else 'N/A'])

    def _load_sequences_from_file(self):
        """Carga todas las secuencias guardadas del archivo JSON"""
        if not os.path.exists(SEQUENCES_FILE):
            return {}
        try:
            with open(SEQUENCES_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as exc:
            self.log(f"Error al cargar secuencias: {exc}")
            return {}

    def _save_sequences_to_file(self, sequences_dict):
        """Guarda todas las secuencias en el archivo JSON"""
        try:
            with open(SEQUENCES_FILE, 'w', encoding='utf-8') as f:
                json.dump(sequences_dict, f, indent=2, ensure_ascii=False)
            self.log(f"Secuencias guardadas en {SEQUENCES_FILE}")
        except Exception as exc:
            self.log(f"Error al guardar secuencias: {exc}")

    def _get_next_sequence_name(self):
        """Obtiene el siguiente nombre disponible (secuencia1, secuencia2, etc)"""
        sequences = self._load_sequences_from_file()
        counter = 1
        while f"secuencia{counter}" in sequences:
            counter += 1
        return f"secuencia{counter}"

    def _save_current_sequence(self, name):
        """Guarda la secuencia actual con el nombre especificado"""
        steps = [self.sequence_listbox.get(i) for i in range(self.sequence_listbox.size())]
        if not steps:
            messagebox.showwarning("Secuencia vacía", "Agrega al menos un relé a la secuencia antes de guardar")
            return False

        sequences = self._load_sequences_from_file()
        sequences[name] = {
            "pasos": steps,
            "fecha_creacion": timestamp()
        }
        self._save_sequences_to_file(sequences)
        self.log(f"Secuencia '{name}' guardada")
        return True

    def _load_sequence(self, name):
        """Carga una secuencia guardada"""
        sequences = self._load_sequences_from_file()
        if name not in sequences:
            messagebox.showerror("Error", f"Secuencia '{name}' no encontrada")
            return False

        steps = sequences[name].get("pasos", [])
        self.sequence_listbox.delete(0, tk.END)
        for step in steps:
            self.sequence_listbox.insert(tk.END, step)
        self.log(f"Secuencia '{name}' cargada")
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

        self.connect_arduino_btn = ttk.Button(frame, text="Conectar Arduino", command=self.connect_arduino)
        self.connect_arduino_btn.grid(column=0, row=2, padx=4, pady=4)
        self.connect_bk_btn = ttk.Button(frame, text="Conectar BK", command=self.connect_bk)
        self.connect_bk_btn.grid(column=1, row=2, padx=4, pady=4)
        self.disconnect_btn = ttk.Button(frame, text="Desconectar todo", command=self.disconnect_all)
        self.disconnect_btn.grid(column=2, row=2, padx=4, pady=4)

    def _build_arduino_controls(self, parent):
        frame = ttk.Labelframe(parent, text="Control Arduino")
        frame.pack(fill='x', pady=6)

        self.relay_state = {}
        self.relay_specs = [
            {"label": "Tail Light", "relay": 1, "index": 0, "pair": False},
            {"label": "Left Light", "relay": 2, "index": 1, "pair": False},
            {"label": "Right Light", "relay": 3, "index": 2, "pair": False},
            {"label": "Stop Light", "relay": [2, 3], "index": 3, "pair": True},
            {"label": "Reverse Light", "relay": 4, "index": 4, "pair": False},
        ]

        self.relay_buttons = []
        relay_frame = ttk.Frame(frame)
        relay_frame.grid(column=0, row=0, columnspan=4, padx=4, pady=4, sticky='w')
        for spec in self.relay_specs:
            relay_box = ttk.Frame(relay_frame)
            relay_box.pack(side='left', padx=6, pady=2)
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

        ttk.Label(frame, text="Leer A0:").grid(column=0, row=2, padx=4, pady=4, sticky='e')
        ttk.Button(frame, text="Leer", command=lambda: self.run_thread(self.read_sensor, 0)).grid(column=1, row=2, padx=4)
        self.sensor_value_label = ttk.Label(frame, text="---")
        self.sensor_value_label.grid(column=2, row=2, padx=4, sticky='w')
        ttk.Button(frame, text="Secuencia de prueba", command=self.open_sequence_window).grid(column=3, row=2, padx=4)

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

    def _build_log_panel(self, parent):
        frame = ttk.Labelframe(parent, text="Log y resultados")
        frame.pack(fill='both', expand=True, pady=6)

        self.log_text = tk.Text(frame, wrap='none', height=16)
        self.log_text.pack(fill='both', expand=True, padx=4, pady=4)

        button_frame = ttk.Frame(frame)
        button_frame.pack(fill='x', pady=4)
        ttk.Button(button_frame, text="Guardar log", command=self.save_log).pack(side='left', padx=4)
        ttk.Button(button_frame, text="Limpiar log", command=lambda: self.log_text.delete('1.0', tk.END)).pack(side='left', padx=4)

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
            messagebox.showwarning("Puerto vacío", "Selecciona un puerto serial para el Arduino")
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
        self.controller.control_relay(relay, state)

    def control_relays(self, relays, state):
        for relay in relays:
            self.controller.control_relay(relay, state)

    def _update_relay_button(self, index, state):
        self.relay_buttons[index].config(text="On" if state else "Off")
        self.relay_buttons[index].configure(style='On.TButton' if state else 'Off.TButton')
        self.relay_buttons[index].configure(background='#2ecc71' if state else '#bdbdbd')
        self.relay_buttons[index].configure(foreground='white' if state else 'black')

    def _start_relay_activity(self, index, spec):
        self.relay_state[index] = True
        self.relay_activation_start[index] = time.time()
        self.root.after(0, lambda idx=index: self._update_relay_button(idx, True))

    def _finish_relay_activity(self, index, spec):
        self.relay_state[index] = False
        started_at = self.relay_activation_start.pop(index, None)
        duration = round(time.time() - started_at, 3) if started_at is not None else 0.0
        a0_value = self.read_sensor_value(0)
        self._append_activity_log(spec['label'], duration, a0_value)
        self.root.after(0, lambda idx=index: self._update_relay_button(idx, False))

    def toggle_relay(self, relay, index):
        new_state = not self.relay_state.get(index, False)
        state = "ON" if new_state else "OFF"
        spec = self.relay_specs[index]

        if new_state:
            self._start_relay_activity(index, spec)
        self.run_thread(self.control_relay, relay, state)
        if not new_state:
            self._finish_relay_activity(index, spec)

    def toggle_relay_pair(self, relays, index):
        new_state = not self.relay_state.get(index, False)
        state = "ON" if new_state else "OFF"
        spec = self.relay_specs[index]

        if new_state:
            self._start_relay_activity(index, spec)
        self.run_thread(self.control_relays, relays, state)
        if not new_state:
            self._finish_relay_activity(index, spec)

    def _relay_spec_by_label(self, label):
        for spec in self.relay_specs:
            if spec['label'] == label:
                return spec
        raise KeyError(f"No se encontró el relé {label}")

    def open_sequence_window(self):
        if self.sequence_window is not None and self.sequence_window.winfo_exists():
            self.sequence_window.deiconify()
            self.sequence_window.focus_set()
            return

        self.sequence_window = tk.Toplevel(self.root)
        self.sequence_window.title("Secuencia de prueba")
        self.sequence_window.geometry("480x650")
        self.sequence_window.transient(self.root)
        self.sequence_window.protocol("WM_DELETE_WINDOW", self.close_sequence_window)
        self._build_sequence_window(self.sequence_window)

    def close_sequence_window(self):
        if self.sequence_window is not None:
            self.sequence_window.destroy()
            self.sequence_window = None

    def _build_sequence_window(self, parent):
        frame = ttk.Frame(parent, padding=12)
        frame.pack(fill='both', expand=True)

        # Sección para crear/agregar nuevos pasos
        ttk.Label(frame, text="Agregar relé:").grid(column=0, row=0, padx=4, pady=4, sticky='e')
        self.sequence_relay_combo = ttk.Combobox(frame, width=24, state='readonly', values=[spec['label'] for spec in self.relay_specs])
        self.sequence_relay_combo.grid(column=1, row=0, padx=4, pady=4, sticky='ew')
        self.sequence_relay_combo.set(self.relay_specs[0]['label'])
        ttk.Button(frame, text="Agregar", command=self.add_to_sequence).grid(column=2, row=0, padx=4, pady=4)

        ttk.Label(frame, text="Repeticiones:").grid(column=0, row=1, padx=4, pady=4, sticky='e')
        self.sequence_repeats_var = tk.IntVar(value=1)
        ttk.Spinbox(frame, from_=1, to=20, width=6, textvariable=self.sequence_repeats_var).grid(column=1, row=1, padx=4, pady=4, sticky='w')

        ttk.Label(frame, text="Tiempo (s):").grid(column=0, row=2, padx=4, pady=4, sticky='e')
        self.sequence_delay_var = tk.DoubleVar(value=1.0)
        ttk.Spinbox(frame, from_=0.0, to=10.0, increment=0.1, width=8, textvariable=self.sequence_delay_var).grid(column=1, row=2, padx=4, pady=4, sticky='w')

        self.sequence_listbox = tk.Listbox(frame, height=5, width=32)
        self.sequence_listbox.grid(column=0, row=3, columnspan=3, padx=4, pady=4, sticky='ew')

        button_row = ttk.Frame(frame)
        button_row.grid(column=0, row=4, columnspan=3, sticky='ew', padx=4, pady=4)
        ttk.Button(button_row, text="Quitar", command=self.remove_selected_sequence_item).pack(side='left', padx=2)
        ttk.Button(button_row, text="Limpiar", command=self.clear_sequence).pack(side='left', padx=2)

        # Sección para guardar/cargar secuencias
        ttk.Separator(frame, orient='horizontal').grid(column=0, row=5, columnspan=3, sticky='ew', padx=4, pady=8)

        ttk.Label(frame, text="Nombre secuencia:").grid(column=0, row=6, padx=4, pady=4, sticky='e')
        self.sequence_name_var = tk.StringVar()
        ttk.Entry(frame, width=24, textvariable=self.sequence_name_var).grid(column=1, row=6, padx=4, pady=4, sticky='ew')
        ttk.Button(frame, text="Guardar", command=self.save_current_sequence).grid(column=2, row=6, padx=4, pady=4)

        ttk.Label(frame, text="Cargar secuencia:").grid(column=0, row=7, padx=4, pady=4, sticky='e')
        self.saved_sequences_combo = ttk.Combobox(frame, width=24, state='readonly')
        self.saved_sequences_combo.grid(column=1, row=7, padx=4, pady=4, sticky='ew')
        self.refresh_saved_sequences_combo()

        button_row2 = ttk.Frame(frame)
        button_row2.grid(column=0, row=8, columnspan=3, sticky='w', padx=4, pady=4)
        ttk.Button(button_row2, text="Cargar", command=self.load_selected_sequence).pack(side='left', padx=2)
        ttk.Button(button_row2, text="Eliminar", command=self.delete_selected_sequence).pack(side='left', padx=2)
        ttk.Button(button_row2, text="Refrescar", command=self.refresh_saved_sequences_combo).pack(side='left', padx=2)

        # Sección de control de ejecución
        ttk.Separator(frame, orient='horizontal').grid(column=0, row=9, columnspan=3, sticky='ew', padx=4, pady=8)

        button_row3 = ttk.Frame(frame)
        button_row3.grid(column=0, row=10, columnspan=3, sticky='w', padx=4, pady=4)
        ttk.Button(button_row3, text="Iniciar", command=self.start_sequence).pack(side='left', padx=2)
        ttk.Button(button_row3, text="Detener", command=self.stop_sequence).pack(side='left', padx=2)

    def add_to_sequence(self):
        label = self.sequence_relay_combo.get()
        if not label:
            return
        self.sequence_listbox.insert(tk.END, label)

    def remove_selected_sequence_item(self):
        selection = self.sequence_listbox.curselection()
        if not selection:
            return
        self.sequence_listbox.delete(selection[0])

    def clear_sequence(self):
        self.sequence_listbox.delete(0, tk.END)

    def refresh_saved_sequences_combo(self):
        """Actualiza el combo box con las secuencias guardadas"""
        sequences = self._load_sequences_from_file()
        sequence_names = list(sequences.keys())
        self.saved_sequences_combo['values'] = sequence_names
        if sequence_names:
            self.saved_sequences_combo.set(sequence_names[0])

    def save_current_sequence(self):
        """Guarda la secuencia actual"""
        name = self.sequence_name_var.get().strip()
        if not name:
            messagebox.showwarning("Nombre vacío", "Ingresa un nombre para la secuencia")
            return

        if self._save_current_sequence(name):
            self.sequence_name_var.set("")
            self.refresh_saved_sequences_combo()

    def load_selected_sequence(self):
        """Carga la secuencia seleccionada"""
        name = self.saved_sequences_combo.get()
        if not name:
            messagebox.showwarning("Selección vacía", "Selecciona una secuencia para cargar")
            return

        if self._load_sequence(name):
            self.refresh_saved_sequences_combo()

    def delete_selected_sequence(self):
        """Elimina la secuencia seleccionada"""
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
        steps = [self.sequence_listbox.get(i) for i in range(self.sequence_listbox.size())]
        if not steps:
            messagebox.showwarning("Secuencia vacía", "Agrega al menos un relé a la secuencia")
            return
        if self.sequence_running:
            return

        self.sequence_running = True
        self.sequence_stop_event = threading.Event()
        repetitions = max(1, int(self.sequence_repeats_var.get()))
        delay = max(0.0, float(self.sequence_delay_var.get()))
        thread = threading.Thread(target=self._run_sequence, args=(steps, repetitions, delay), daemon=True)
        thread.start()

    def stop_sequence(self):
        if self.sequence_stop_event is not None:
            self.sequence_stop_event.set()
        self.sequence_running = False

    def _run_sequence(self, steps, repetitions, delay):
        try:
            for _ in range(repetitions):
                if self.sequence_stop_event is not None and self.sequence_stop_event.is_set():
                    break
                for label in steps:
                    if self.sequence_stop_event is not None and self.sequence_stop_event.is_set():
                        break
                    spec = self._relay_spec_by_label(label)
                    self._activate_sequence_step(spec)
                    if delay > 0:
                        time.sleep(delay)
                    self._deactivate_sequence_step(spec)
            self.root.after(0, lambda: self.log("Secuencia finalizada"))
        except Exception as exc:
            self.root.after(0, lambda: messagebox.showerror("Error en secuencia", str(exc)))
        finally:
            self.root.after(0, lambda: setattr(self, 'sequence_running', False))

    def _activate_sequence_step(self, spec):
        self._start_relay_activity(spec['index'], spec)
        if spec['pair']:
            self.control_relays(spec['relay'], 'ON')
        else:
            self.control_relay(spec['relay'], 'ON')

    def _deactivate_sequence_step(self, spec):
        if spec['pair']:
            self.control_relays(spec['relay'], 'OFF')
        else:
            self.control_relay(spec['relay'], 'OFF')
        self._finish_relay_activity(spec['index'], spec)

    def send_pwm(self):
        try:
            pin = int(self.pwm_pin_var.get())
            value = int(self.pwm_value_var.get())
        except ValueError:
            messagebox.showerror("Valor inválido", "Pin y valor PWM deben ser números")
            return
        self.run_thread(self.controller.set_pwm, pin, value)

    def read_sensor_value(self, channel):
        response = self.controller.read_sensor(channel)
        if response:
            return response.strip()
        return ""

    def read_sensor(self, channel):
        response = self.read_sensor_value(channel)
        if response:
            self.root.after(0, lambda: self.sensor_value_label.config(text=response))
        return response

    def configure_bk(self):
        voltage = self.bk_voltage_var.get()
        current = self.bk_current_var.get()
        self.run_thread(self.controller.set_bk_voltage_current, voltage, current)

    def set_bk_output(self, enabled):
        self.controller.set_bk_output(enabled)

    def query_bk(self, query):
        response = self.controller.query_bk(query)
        if response:
            value = self.controller.parse_bk_value(response)
            if "VOLT" in query.upper():
                self.root.after(0, lambda: self.bk_voltage_label.config(text=f"{value} V"))
            elif "CURR" in query.upper():
                self.root.after(0, lambda: self.bk_current_label.config(text=f"{value} A"))

    def save_log(self):
        default_name = os.path.join(LOG_DIR, f"control_log_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
        path = filedialog.asksaveasfilename(initialfile=default_name, defaultextension='.txt', filetypes=[('Text files', '*.txt')])
        if path:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.log_text.get('1.0', tk.END))
            self.log(f"Log guardado en {path}")

    def log(self, message):
        self.enqueue_log(f"[{timestamp()}] {message}")

    def run_thread(self, target, *args, **kwargs):
        thread = threading.Thread(target=self._thread_worker, args=(target, args, kwargs), daemon=True)
        thread.start()

    def _thread_worker(self, target, args, kwargs):
        try:
            target(*args, **kwargs)
        except Exception as exc:
            self.log(f"Error: {exc}")
            messagebox.showerror("Error", str(exc))


if __name__ == '__main__':
    root = tk.Tk()
    app = App(root)
    root.mainloop()
