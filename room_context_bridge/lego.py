"""Passive Robot Inventor telemetry over USB or a paired Bluetooth serial port."""
import json
import queue
import threading
import time
from tkinter import ttk


def ports():
    from serial.tools import list_ports
    result = {}
    for port in list_ports.comports():
        if (port.vid,port.pid)==(0x0694,0x0010):
            label = "USB · LEGO Robot Inventor"
        elif port.hwid.upper().startswith("BTHENUM"):
            label = "Bluetooth · "+port.description
        else:
            continue
        result[f"{port.device} · {label}"] = port.device
    return result


def telemetry(line):
    try:
        msg = json.loads(line)
    except (ValueError,RecursionError):
        return {}
    if not isinstance(msg,dict) or not isinstance(msg.get("p"),list):
        return {}
    values = msg["p"]
    if type(msg.get("m")) is not int:
        return {}
    if msg["m"]==2 and len(values)>=2 and type(values[1]) is int and 0<=values[1]<=100:
        return {"battery":values[1]}
    if msg.get("m")==0 and len(values)>=6 and all(
        isinstance(v,list) and v and type(v[0]) is int and 0<=v[0]<=255 for v in values[:6]
    ):
        return {"ports":[v[0] for v in values[:6]]}
    return {}


def reader(label,device,stop,updates):
    import serial
    try:
        if ports().get(label)!=device or stop.is_set():
            return
        with serial.Serial(device,115200,timeout=.2) as port:
            updates.put("open")
            buf = bytearray()
            last = 0
            latest = {}
            while not stop.is_set():
                chunk = port.read(min(4096,max(1,port.in_waiting)))
                if chunk:
                    buf.extend(chunk.replace(b"\r",b"\n"))
                    while b"\n" in buf:
                        line,_,buf = buf.partition(b"\n")
                        if line and len(line)<=16384:
                            latest.update(telemetry(line))
                    if len(buf)>16384:
                        buf.clear()
                if latest and time.monotonic()-last>=.25:
                    updates.put(latest)
                    latest = {}
                    last = time.monotonic()
    except (OSError,ValueError):
        pass
    finally:
        updates.put("closed")


class HubPanel:
    def __init__(self,parent):
        self.parent = parent
        self.job = self.stop = self.last = None
        self.options = {}
        ttk.Label(parent,text="LEGO MINDSTORMS · 51515",font=("Segoe UI",15,"bold")).pack(anchor="w")
        ttk.Label(parent,text="Только чтение · моторы отключены от управления").pack(anchor="w",pady=6)
        bar = ttk.Frame(parent)
        bar.pack(fill="x",pady=12)
        self.combo = ttk.Combobox(bar,state="readonly")
        self.combo.pack(side="left",expand=True,fill="x")
        self.scan = ttk.Button(bar,text="Обновить",command=self.refresh)
        self.connect = ttk.Button(bar,text="Подключить",command=self.open,state="disabled")
        self.drop = ttk.Button(bar,text="Отключить",command=self.disconnect,state="disabled")
        for button in (self.scan,self.connect,self.drop):
            button.pack(side="left",padx=(8,0))
        self.status = ttk.Label(parent,foreground="#096856",wraplength=690)
        self.status.pack(anchor="w",pady=8)
        self.battery = ttk.Label(parent)
        self.battery.pack(anchor="w",pady=10)
        self.table = ttk.Treeview(parent,columns=("port","device"),show="headings",height=6)
        self.table.heading("port",text="Порт блока")
        self.table.heading("device",text="Тип устройства по данным блока")
        self.table.pack(fill="x")
        for name in "ABCDEF":
            self.table.insert("","end",iid=name,values=(name,"—"))
        self.reset()
        self.status.configure(text="Нет подключения")
        self.combo.bind("<<ComboboxSelected>>",lambda _:self.connect.configure(state="normal"))

    def reset(self):
        self.last = None
        self.battery.configure(text="Заряд: нет данных")
        for name in "ABCDEF":
            self.table.set(name,"device","—")

    def refresh(self):
        if self.job:
            return
        self.combo.set("")
        self.connect.configure(state="disabled")
        try:
            self.options = ports()
        except (ImportError,OSError) as exc:
            self.status.configure(text="Не установлен pyserial" if isinstance(exc,ImportError)
                                  else "Не удалось получить список портов")
            self.combo.configure(values=())
            return
        self.combo.configure(values=list(self.options))
        usb = [k for k in self.options if "· USB ·" in k]
        if len(usb)==1:
            self.combo.set(usb[0])
            self.connect.configure(state="normal")
        self.status.configure(text="Выберите порт блока. Bluetooth-порты могут принадлежать другим устройствам."
                              if self.options else "Нет USB-блока или Bluetooth COM-порта. Проверьте кабель данных или сопряжение в Windows.")

    def open(self):
        label = self.combo.get()
        if self.job or label not in self.options:
            return
        self.reset()
        self.stop = threading.Event()
        self.updates = queue.SimpleQueue()
        self.job = threading.Thread(target=reader,args=(label,self.options[label],self.stop,self.updates),
                                    name="lego-serial",daemon=True)
        for widget in (self.combo,self.scan,self.connect):
            widget.configure(state="disabled")
        self.drop.configure(state="normal")
        self.status.configure(text="Подключение…")
        self.job.start()
        self.parent.after(150,self.poll)

    def poll(self):
        while not self.updates.empty():
            event = self.updates.get()
            if event=="closed":
                self.job = None
                self.reset()
                self.combo.configure(state="readonly")
                self.scan.configure(state="normal")
                self.connect.configure(state="normal")
                self.drop.configure(state="disabled")
                self.status.configure(text="Отключено" if self.stop.is_set() else
                                      "Порт недоступен или связь потеряна. Обновите список.")
                return
            if self.stop.is_set():
                continue
            if event=="open":
                self.status.configure(text="COM-порт открыт · жду данных блока")
            elif isinstance(event,dict):
                self.last = time.monotonic()
                self.status.configure(text="Получаю телеметрию")
                if "battery" in event:
                    self.battery.configure(text=f"Заряд: {event['battery']} %")
                for name,code in zip("ABCDEF",event.get("ports",[])):
                    self.table.set(name,"device",f"ID {code}" if code else "Свободен")
        if self.last and time.monotonic()-self.last>8:
            self.reset()
            self.status.configure(text="Порт открыт · телеметрия устарела")
        self.parent.after(150,self.poll)

    def indicator(self):
        if self.job and not self.stop.is_set():
            return "LEGO: данные" if self.last else "LEGO: порт"
        return "LEGO: выкл"

    def disconnect(self):
        if self.job:
            self.stop.set()
            self.status.configure(text="Отключение…")

    def close(self):
        self.disconnect()
        if self.job:
            self.job.join(timeout=.5)
