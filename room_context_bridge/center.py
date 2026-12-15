"""Windows desktop coordination center. Startup is offline until the operator acts."""
import asyncio
import json
import os
import secrets
import sqlite3
import threading
import time
import tkinter as tk
import webbrowser
from http.server import ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from uuid import UUID

import qrcode
from PIL import Image, ImageTk

from . import mobile, phone_chat, phone_viewer, shared_plan, virtual_nav, observations, coordination, reply_voice
from .map_editor import Handler
from .lego import HubPanel
from . import profiles, startup, hearing
from .profile_panel import ProfilePanel


def display(widget, text):
    if getattr(widget,"last",None) == text:
        return
    widget.configure(state="normal")
    widget.delete("1.0","end")
    widget.insert("end",text)
    widget.configure(state="disabled")
    widget.last = text


def panel(parent, title):
    tab = ttk.Frame(parent, padding=14)
    parent.add(tab,text=title)
    return tab


def logbox(parent, height=8):
    return ScrolledText(parent,wrap="word",height=height,width=32,state="disabled",
                        relief="flat",padx=12,pady=10,font=("Segoe UI",10),
                        foreground="#163535",background="white")


class Center:
    def __init__(self, root, loop):
        self.root, self.loop = root, loop
        self.folder = Path(os.environ["LOCALAPPDATA"])/"RoomContextBridge"
        self.preset = self.folder/"mobile-preset.json"
        self.server = self.service = self.editor = self.route = self.point = None
        self.tid = self.version = None
        self.closing = False
        self.ended = False
        self.agent_finished = False
        self.first_turn = None
        root.title("Room Context · Центр координации")
        root.geometry(f"{min(1000,root.winfo_screenwidth()-40)}x{min(870,root.winfo_screenheight()-90)}")
        root.minsize(840,600)
        root.option_add("*Font","{Segoe UI} 10")
        style = ttk.Style(root)
        style.configure("TNotebook.Tab",padding=(12,7))
        style.configure("TButton",padding=(8,4))
        header = tk.Frame(root,bg="#154d48",padx=18,pady=12)
        header.pack(fill="x")
        tk.Label(header,text="Центр координации",bg="#154d48",fg="white",
                 font=("Segoe UI",15,"bold")).pack(side="left")
        self.end = ttk.Button(header,text="Завершить сеанс",command=self.stop)
        self.end.pack(side="right")
        self.lights = tk.Label(header,bg="#154d48",fg="#e2faf5")
        self.lights.pack(side="right",padx=12)
        tabs = self.tabs = ttk.Notebook(root)
        tabs.pack(fill="both",expand=True,padx=12,pady=12)
        home = self.home = panel(tabs,"Сеанс")
        camera = self.camera = panel(tabs,"Камера и звук")
        self.events = panel(tabs,"События")
        self.map = panel(tabs,"Карта")
        self.lego = HubPanel(panel(tabs,"LEGO"))
        self.journal = panel(tabs,"Журнал")
        self.settings = panel(tabs,"Настройки")
        self.build_home(home)
        self.build_settings()
        self.profile_tab = panel(tabs,"Профиль")
        self.profile = ProfilePanel(self,self.profile_tab)
        self.saved_chats()
        self.build_camera(camera)
        self.event_text = logbox(self.events)
        self.event_text.pack(fill="both",expand=True)
        self.build_map()
        self.build_journal()
        tabs.bind("<<NotebookTabChanged>>",self.tab_changed)
        root.protocol("WM_DELETE_WINDOW",self.close)
        self.refresh()

    def build_home(self, home):
        home.columnconfigure(1,weight=1)
        home.rowconfigure(5,weight=1)
        try:
            preset = json.loads(self.preset.read_text(encoding="utf-8-sig"))
            if not isinstance(preset,dict):
                preset = {}
        except (OSError,ValueError):
            preset = {}
        self.address = ttk.Combobox(home,values=mobile.local_addresses(),state="readonly")
        self.address.set(preset.get("address",""))
        self.chat = ttk.Combobox(home)
        self.chat.set(preset.get("chat_id",""))
        self.options = {}
        for i,(label,widget) in enumerate((("Домашний IP ПК",self.address),("Чат Codex · UUID",self.chat))):
            ttk.Label(home,text=label).grid(row=i,column=0,sticky="w",padx=(0,12))
            widget.grid(row=i,column=1,sticky="ew",pady=4)
        self.list_btn = ttk.Button(home,text="Список чатов",command=self.fetch)
        self.list_btn.grid(row=1,column=2,padx=10)
        self.launch = ttk.Button(home,text="Начать сеанс",command=self.start)
        self.launch.grid(row=0,column=2,padx=10)
        self.state = ttk.Label(home,text="Сеанс не запущен",foreground="#096856",wraplength=730)
        self.state.grid(row=2,columnspan=3,sticky="w",pady=10)
        self.code = ttk.Label(home)
        self.code.image = None
        self.code.grid(row=3,columnspan=3,pady=4)
        self.details = ttk.Label(home,justify="center",wraplength=680)
        self.details.grid(row=4,columnspan=3,pady=4)
        self.summary = logbox(home)
        self.summary.grid(row=5,columnspan=3,sticky="nsew",pady=(10,0))
        display(self.summary,"Разрешения на следующий сеанс доступны во вкладке «Профиль».")
        self.copy = ttk.Button(home,text="Скопировать стартовую фразу",command=self.copy_prompt)
        self.copy.grid(row=6,columnspan=3,pady=4)
        self.copy.grid_remove()

    def saved_chats(self):
        try:
            with phone_chat.database(create=True) as db:
                for tid,label in db.execute("SELECT chat,label FROM center_profiles ORDER BY saved DESC"):
                    self.options[f"{label.split(' · ')[0]} · {tid}" if label!=tid else tid] = tid
            self.chat.configure(values=list(self.options))
        except phone_chat.ERRORS:
            self.state.configure(text="Не удалось загрузить список профилей")

    def copy_prompt(self):
        if self.connected() and self.tid==phone_chat.wake_target():
            self.root.clipboard_clear()
            self.root.clipboard_append(startup.prompt(self.tid))
            self.copy.grid_remove()

    def build_camera(self, tab):
        view = tk.Canvas(tab,highlightthickness=0)
        scroll = ttk.Scrollbar(tab,orient="vertical",command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        view.pack(fill="both",expand=True)
        inner = ttk.Frame(view)
        window = view.create_window(0,0,anchor="nw",window=inner)
        view.bind("<Configure>",lambda e:view.itemconfigure(window,width=e.width))
        inner.bind("<Configure>",lambda e:view.configure(scrollregion=view.bbox("all")))
        self.halt,self.shutdown,self.activity,self.autoview = phone_viewer.build_viewer(
            self.root,inner,self.loop,coordinator=self.connected)

    def connected(self):
        if self.service and self.service.session and self.service.expires>time.monotonic():
            return self.tid,self.service.owner
        return None

    def build_settings(self):
        page = self.settings
        self.armed = tk.BooleanVar()
        self.scenes = tk.BooleanVar()
        self.shots = tk.BooleanVar()
        self.setting_state = ttk.Label(page,wraplength=680)
        self.setting_state.pack(anchor="w",pady=8)
        self.arm = ttk.Checkbutton(page,text="Ожидание Codex · до 30 минут",
            variable=self.armed,command=lambda:self.configure(arm=self.armed.get()))
        self.frames = ttk.Checkbutton(page,text="Передавать автокадры и описания в выбранный чат",
            variable=self.scenes,command=lambda:self.configure(scenes=self.scenes.get()))
        self.shutter = ttk.Checkbutton(page,text="Разрешить кнопку «Снимай» на телефоне до конца сеанса",
                                       variable=self.shots,command=self.toggle_shots)
        for box in (self.arm,self.frames,self.shutter):
            box.pack(anchor="w",pady=6)
        sound = ttk.LabelFrame(page,text="Озвучка ответов",padding=14)
        sound.pack(fill="x",pady=16)
        sound.columnconfigure(1,weight=1)
        self.voices = {f"{v['name']} · {v['language'].upper()}":v["id"] for v in reply_voice.catalog()}
        self.outputs = {"По нажатию":"text","Агент может говорить на основном телефоне":"phone",
                        "Агент может говорить через телефон с камерой":"redmi"}
        self.voice = ttk.Combobox(sound,state="readonly",values=list(self.voices))
        self.output = ttk.Combobox(sound,state="readonly",values=list(self.outputs))
        self.speed,self.volume = tk.IntVar(value=100),tk.IntVar(value=65)
        for i,(label,control) in enumerate((
                ("Голос и язык",self.voice),("Выход",self.output),
                ("Темп, %",tk.Scale(sound,orient="horizontal",from_=75,to=135,resolution=5,variable=self.speed)),
                ("Громкость, %",tk.Scale(sound,orient="horizontal",from_=0,to=100,resolution=5,variable=self.volume)))):
            ttk.Label(sound,text=label).grid(row=i,column=0,sticky="w",padx=8)
            control.grid(row=i,column=1,sticky="ew",pady=4)
        self.save_sound = ttk.Button(sound,text="Применить",command=self.apply_sound)
        self.save_sound.grid(row=4,column=1,sticky="e",pady=6)
        self.settings_ready(False)

    def settings_ready(self,paired):
        self.shutter.configure(state="normal" if paired else "disabled")
        if not paired:
            self.shots.set(False)
        scoped = paired and self.tid==phone_chat.wake_target()
        for widget in (self.arm,self.frames):
            widget.configure(state="normal" if scoped else "disabled")
        self.save_sound.configure(state="normal" if paired and self.voices else "disabled")
        if not paired:
            self.armed.set(False)
            self.scenes.set(False)
            self.voice.set("")
            self.output.set("")
        self.setting_state.configure(text=("Подключите телефон на вкладке «Сеанс»" if not paired else
            "Ожидание и автокадры доступны для этого чата" if scoped else
            "Для этого чата не настроен хук ожидания. Доступны переписка и озвучка."))

    def toggle_shots(self):
        if not self.connected():
            self.shots.set(False)
            return
        target = phone_chat.perception.target() if self.shots.get() else None
        if self.shots.get() and not target:
            self.setting_state.configure(text="Сначала разрешите снимки агентам на вкладке «Камера и звук».")
            self.shots.set(False)
            return
        self.service.allow_shots(target)
        self.setting_state.configure(text="Кнопка «Снимай» включена" if target else "Съёмка с телефона отключена")

    def configure(self,**changes):
        if not self.connected():
            return
        if changes.get("scenes") and not messagebox.askokcancel("Автокадры",
                "Описания и разрешённые миниатюры могут попасть в чат. Включить до конца сеанса?",
                parent=self.root):
            self.scenes.set(False)
            return
        try:
            page = phone_chat.phone_page(*self.connected(),**changes)
            self.armed.set(page["armed"])
            self.scenes.set(bool(page["scene"] and page["scene"]["enabled"]))
            if not changes:
                self.voice.set(next((name for name,key in self.voices.items() if key==page["speaker"]),""))
                self.output.set(next(k for k,v in self.outputs.items() if v==page["playback"]["output"]))
                self.speed.set(page["playback"]["speed"])
                self.volume.set(page["playback"]["volume"])
            else:
                self.setting_state.configure(text="Настройки применены")
        except (TypeError,*phone_chat.ERRORS):
            self.setting_state.configure(text="Не удалось применить настройки. Проверьте разрешения и подключение.")

    def apply_sound(self):
        if self.voice.get() not in self.voices or self.output.get() not in self.outputs:
            return
        self.service.interrupt_speech(self.tid)
        self.configure(speaker=self.voices[self.voice.get()],playback=dict(
            speed=self.speed.get(),volume=self.volume.get(),output=self.outputs[self.output.get()]))

    def fetch(self):
        async def load():
            try:
                async with mobile.codex() as rpc:
                    data = await mobile.request(rpc,"thread/list",limit=50,archived=False)
                self.options = {f"{t.get('name') or 'Чат'} · {t['id']}":t["id"] for t in data["data"]}
                self.saved_chats()
                self.chat.configure(values=list(self.options))
                self.state.configure(text="Выберите чат из списка или введите UUID")
            except Exception:
                self.state.configure(text="Список чатов недоступен")
            finally:
                if not self.server:
                    self.list_btn.configure(state="normal")
        self.list_btn.configure(state="disabled")
        self.loop.create_task(load())

    def start(self):
        if self.server:
            return
        address = self.address.get()
        try:
            choice = self.chat.get().strip()
            tid = str(UUID(self.options.get(choice,choice)))
            if address not in mobile.local_addresses():
                raise ValueError
        except ValueError:
            self.state.configure(text="Проверьте IP компьютера и UUID чата")
            return
        try:
            with phone_chat.database(create=True) as db:
                prefs = profiles.load(db,tid)
                prefs["wake_word"] = hearing.wake_word(tid,db)
        except phone_chat.ERRORS:
            self.state.configure(text="Не удалось прочитать профиль")
            return
        if tid!=phone_chat.wake_target():
            prefs.update(wait=False,scenes=False,vision=False,auto_start=False)
        enabled = [box.cget("text") for key,box in self.profile.controls.items() if prefs[key]]
        enabled.extend(k for k,v in self.outputs.items() if v==prefs["output"]!="text")
        if not messagebox.askokcancel("Подключить телефон?",
                f"Открыть HTTPS в домашней сети на {address}?\nЧат: {choice}\n"
                "Режим MCP: история для чтения и отдельная переписка. Только для личного телефона.\n"
                + "\n".join(enabled),
                parent=self.root):
            return
        self.prefs = prefs
        try:
            self.folder.mkdir(parents=True,exist_ok=True)
            preset = json.loads(self.preset.read_text(encoding="utf-8-sig")) if self.preset.exists() else {}
            if isinstance(preset,dict):
                preset.update(address=address,chat_id=tid)
                self.preset.write_text(json.dumps(preset),encoding="utf-8")
        except (OSError,ValueError):
            self.state.configure(text="Не удалось сохранить выбор чата")
        self.tid = tid
        self.ended = False
        self.agent_finished = False
        for widget in (self.launch,self.list_btn,self.chat,self.address):
            widget.configure(state="disabled")
        self.state.configure(text="Проверяю чат…")
        self.server = self.loop.create_task(self.run(address,tid))
        self.server.add_done_callback(self.finished)

    async def run(self,address,tid):
        async with mobile.codex() as rpc:
            chats = await mobile.single_chat(rpc,tid)
        self.service = mobile.Companion(chats)
        self.service.on_pair = self.paired
        await mobile.serve(address,self.service,self.ready,on_end=self.end_activity)

    def paired(self):
        service,tid,p = self.service,self.tid,self.prefs
        owner = service.owner
        self.hide_code()
        self.settings_ready(True)
        warnings = []

        def report(text,manual=False):
            if self.service is service and not self.ended:
                self.state.configure(text=" · ".join([service.chats[tid][0],"Телефон подключён",*warnings,text]))
                if manual:
                    self.copy.grid()
        try:
            with phone_chat.database() as db:
                phone_chat.channel(db,tid,owner)
                db.execute("INSERT OR REPLACE INTO session_limits VALUES(?,?,?,?,?,?)",
                           (tid,owner,p["min_interval"],p["max_pixels"],p["wake_word"],p["keep_minutes"]))
            service.speech.idle_seconds = 60*p["keep_minutes"]
            if p["wait"]:
                phone_chat.phone_page(tid,owner,arm=True)
            target = p["target"]
            if target and phone_chat.perception.target()!=target:
                warnings.append("Камера недоступна или изменилась")
                target = None
            if target and p["shots"]:
                service.allow_shots(target)
            if target and p["scenes"]:
                phone_chat.phone_page(tid,owner,scenes=True,expected_camera=target)
                if p["vision"]:
                    with phone_chat.database() as db:
                        feed = phone_chat.perception.active(db,tid,owner)
                        epoch = feed["epoch"] if feed and feed["target"]==target else None
                    if not epoch or not self.autoview(target,(tid,owner,epoch)):
                        warnings.append("Автосъёмка не запущена. См. «Камера и звук»")
            if p["output"]=="phone" or (p["output"]=="redmi" and target):
                try:
                    with phone_chat.database() as db:
                        phone_chat.channel(db,tid,owner)
                        sound = reply_voice.settings(db,tid,owner)
                        sound["output"] = p["output"]
                        reply_voice.select(db,tid,reply_voice.preference(db,tid),owner,**sound)
                        if p["output"]=="redmi" and db.execute(
                                "SELECT target FROM speech_settings WHERE chat=?",(tid,)).fetchone()[0]!=target:
                            raise ValueError
                except phone_chat.ERRORS:
                    warnings.append("Автоозвучка недоступна")
            self.configure()
            if p["auto_start"]:
                epoch = startup.armed(tid,owner)
                report("Запрашиваю первый ход…")
                self.first_turn = self.loop.create_task(startup.start(tid,owner,service.chats[tid][1],epoch,report))
            else:
                report("Ожидание включено" if p["wait"] else "Готово",p["wait"])
        except (TypeError,*phone_chat.ERRORS):
            report("Профиль применён не полностью. Проверьте настройки.")

    def ready(self,service,fingerprint):
        self.code.image = ImageTk.PhotoImage(qrcode.make(service.origin,box_size=6,border=4).get_image())
        self.code.configure(image=self.code.image)
        self.details.configure(text=f"{service.origin}    ·    Код на 5 минут: {service.pin}\nSHA-256: {fingerprint}")
        self.state.configure(text=f"{service.chats[self.tid][0]}   ·   Ожидаю телефон")
        display(self.summary,"Сверьте отпечаток сертификата на телефоне перед вводом кода.")

    def hide_code(self):
        self.code.configure(image="")
        self.code.image = None
        self.details.configure(text="")

    def finished(self,job):
        self.hide_code()
        self.settings_ready(False)
        self.service = self.server = None
        outcome = "Агент завершил сеанс" if self.agent_finished else "Сеанс завершён"
        if not job.cancelled() and job.exception():
            outcome = "Не удалось запустить или завершить сеанс. Проверьте чат и подключение."
        self.state.configure(text=outcome)
        self.address.configure(state="readonly")
        for widget in (self.launch,self.list_btn,self.chat):
            widget.configure(state="normal")
        display(self.summary,"Нет активного подключения")
        display(self.event_text,"Нет активного подключения")

    def inspect(self):
        service = self.service
        if not self.connected():
            return
        self.shots.set(bool(service.shot_target))
        with phone_chat.database() as db:
            if db.execute("SELECT 1 FROM activities WHERE chat=? AND owner=? AND finished=1",
                          (self.tid,service.owner)).fetchone():
                self.agent_finished = True
                self.root.after_idle(lambda: self.stop() if self.service is service else None)
                return
            phone_chat.channel(db,self.tid,service.owner)
            goal = phone_chat._intent(db,self.tid)
            wake = db.execute("SELECT * FROM phone_wake WHERE chat=? AND owner=? AND until>?",
                              (self.tid,service.owner,time.time())).fetchone()
            self.armed.set(bool(wake))
            self.scenes.set(bool(db.execute("SELECT 1 FROM scene_feed WHERE chat=? AND owner=?",
                                            (self.tid,service.owner)).fetchone()))
            events = db.execute("""SELECT at,source,kind,ack,notified,payload FROM coordination_events
                WHERE chat=? AND owner=? ORDER BY id DESC LIMIT 60""",(self.tid,service.owner)).fetchall()
            count = db.execute("SELECT count(*) FROM coordination_events WHERE chat=? AND owner=? AND ack=0",
                               (self.tid,service.owner)).fetchone()[0]
            changes = db.execute("""SELECT at,goal,reason FROM coordination_goals WHERE chat=?
                                    ORDER BY revision DESC LIMIT 8""",(self.tid,)).fetchall()
            messages = db.execute("SELECT role,text FROM messages WHERE chat=? ORDER BY id DESC LIMIT 5",
                                  (self.tid,)).fetchall()
        waiting = "Ожидание выключено" if not wake else (
            "Codex ждёт события" if wake["listening"]>time.time() else "Ожидание разрешено")
        activity = goal["activity"]
        modes = phone_chat.activity.MODES
        lines = [waiting+f"   ·   В очереди: {count}", "",
                 "Занятие: "+modes[activity["mode"]],"Цель: "+(goal["goal"] or "Не задана")]
        if activity["detail"]:
            lines.append("Сейчас: "+activity["detail"])
        if activity["interrupted"]:
            previous = activity["interrupted"]
            lines.append("На паузе: "+modes[previous["mode"]]+" · "+(previous["detail"] or ""))
        if activity["note"]:
            lines.append("Заметка: "+activity["note"])
        if activity["wake_sources"]:
            labels = {"phone":"телефон","virtual":"маршрут","hearing":"обращение","scene":"смена сцены"}
            lines.append("Позвать: "+", ".join(labels[k] for k in activity["wake_sources"]))
        if activity["timer_at"]:
            lines.append("Разовый таймер: "+time.strftime("%H:%M:%S",time.localtime(activity["timer_at"])))
        elif activity["timer_seconds"]:
            lines.append(f"Разовый таймер после ответа: {activity['timer_seconds']} с")
        lines.extend(["","Переписка с телефона"])
        lines.extend(("Вы: " if m["role"]=="user" else "Агент: ")+m["text"] for m in reversed(messages))
        lines.extend(["","Смена цели"])
        for row in changes:
            lines.append(time.strftime("%H:%M",time.localtime(row["at"]))+"   "+(row["goal"] or "Цель снята"))
            if row["reason"]:
                lines.append("    "+row["reason"])
        display(self.summary,"\n".join(lines))
        lines = []
        sources = {"virtual":"Симуляция","phone":"Телефон","hearing":"Автослух","scene":"Автокадр",
                   "camera":"Камера","agent":"Агент","microphone":"Микрофон"}
        kinds = {"message":"Сообщение","activity":"Смена занятия","description":"Описание","speech":"Речь","level":"Уровень звука",
                 "addressed":"Обращение","baseline":"Первый кадр","changed":"Изменение сцены",
                 "goal_set":"Новая цель","goal_cleared":"Цель снята","go":"Старт","stop":"Стоп",
                 "arrived":"Прибытие","invalidated":"Маршрут изменён","reset":"Сброс","stopped":"Остановка"}
        for e in events:
            state = "Обработано" if e["ack"] else "Уведомление создано" if e["notified"] else "В очереди"
            source = sources.get(e["source"],e["source"])
            kind = kinds.get(e["kind"],e["kind"])
            lines.append(f"{time.strftime('%H:%M:%S',time.localtime(e['at']))}    {source} · {kind}    {state}")
            payload = json.loads(e["payload"])
            if e["kind"]=="activity":
                lines.append("    "+modes[payload["mode"]])
                if payload.get("reason"):
                    lines.append("    "+payload["reason"])
            detail = payload.get("description") or payload.get("text")
            if detail:
                lines.append("    "+detail[:500])
        display(self.event_text,"\n".join(lines) or "Событий пока нет")

    def build_map(self):
        bar = ttk.Frame(self.map)
        bar.pack(fill="x")
        for label,action in (("Идти к точке","go"),("Остановить","stop"),("На базу","reset")):
            ttk.Button(bar,text=label,command=lambda a=action:self.move(a)).pack(side="left",padx=3)
        ttk.Button(bar,text="Открыть редактор",command=self.open_editor).pack(side="right")
        self.position = ttk.Label(self.map,text="Виртуальная карта")
        self.position.pack(anchor="w",pady=8)
        self.canvas = tk.Canvas(self.map,background="#f2f6f5",highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Button-1>",self.pick)
        self.transform = None

    def open_editor(self):
        try:
            if not self.editor:
                self.editor = ThreadingHTTPServer(("127.0.0.1",0),Handler)
                self.editor.host = f"127.0.0.1:{self.editor.server_port}"
                self.editor.key = secrets.token_hex(24)
                self.thread = threading.Thread(target=self.editor.serve_forever,args=(.1,),daemon=True)
                self.thread.start()
            if not webbrowser.open(f"http://{self.editor.host}/#{self.editor.key}"):
                raise OSError
        except OSError:
            self.position.configure(text="Не удалось открыть редактор карты")

    def pick(self,event):
        if self.transform:
            x,y,k,w,h = self.transform
            i,j = int((event.x-x)//k),int((event.y-y)//k)
            self.point = (i,j) if 0<=i<w and 0<=j<h else None
            self.draw()

    def move(self,action):
        if not self.version or (action=="go" and not self.point):
            self.position.configure(text="Выберите точку на карте")
            return
        result = virtual_nav.navigate(action,*(self.point or (None,None)),version=self.version)
        if not result["available"]:
            messagebox.showinfo("Виртуальная карта",{
                "busy_stop_first":"Сначала остановите движение.",
                "map_changed_reset_required":"Карта изменилась. Верните маркер на базу.",
                "blocked_or_unreachable":"Точка занята или нет пути."
            }.get(result["reason"],"Карта недоступна или изменилась."),parent=self.root)
            return
        self.route = result.get("route_id") if result["state"]=="moving" else None
        if self.connected():
            coordination.record((self.tid,self.service.owner),"virtual",action,result)
        self.point = None
        self.draw()

    def draw(self):
        canvas = self.canvas
        canvas.delete("all")
        self.transform = None
        try:
            with shared_plan._store() as data:
                plan = data["plan"]
                if not plan:
                    raise ValueError
            nav = virtual_nav.navigate(include_path=True)
            if data["version"] != self.version:
                self.point = None
                self.version = data["version"]
            w,h = plan["width"],plan["height"]
            scale = min((canvas.winfo_width()-24)/w,(canvas.winfo_height()-24)/h)
            if scale <= 0:
                return
            x,y = (canvas.winfo_width()-scale*w)/2,(canvas.winfo_height()-scale*h)/2
            self.transform = x,y,scale,w,h
            colors = ["#bce3d6","#cddff5","#f9dfa6","#e7d2ef","#f4cfc5"]
            rooms = {r["id"]:r["name"] for r in plan["rooms"]}
            palette = {key:colors[i%len(colors)] for i,key in enumerate(rooms)}
            palette.update({0:"#f2f6f5",-1:"#475b60"})
            image = Image.new("RGB",(w,h))
            from PIL import ImageColor
            rgb = {key:ImageColor.getrgb(color) for key,color in palette.items()}
            image.putdata([rgb[c] for c in plan["cells"]])
            canvas.image = ImageTk.PhotoImage(image.resize((max(1,round(w*scale)),max(1,round(h*scale))),
                                                           Image.Resampling.NEAREST))
            canvas.create_image(x,y,image=canvas.image,anchor="nw")
            for n in data["notes"]:
                if n["furniture"]:
                    left,top = x+n["x"]*scale,y+n["y"]*scale
                    canvas.create_rectangle(left,top,left+n["width"]*scale,top+n["height"]*scale,
                                            fill="#607b82",outline="white")
            def at(pt):
                return (x+(pt[0]+.5)*scale,y+(pt[1]+.5)*scale)
            def dot(pt,color,radius):
                i,j = at(pt)
                canvas.create_oval(i-radius,j-radius,i+radius,j+radius,fill=color,outline="white",width=2)
            if plan.get("base"):
                dot(plan["base"],"#164b4a",8)
            if self.point:
                dot(self.point,"#cf7216",6)
            if not nav["available"] or nav["version"]!=self.version:
                self.position.configure(text="Симуляция · проверьте базу или сбросьте маркер после правки карты")
                return
            path = nav["path"][nav["step"]:]
            if len(path)>1 and nav["state"]=="moving":
                canvas.create_line(*[v for pt in path for v in at(pt)],fill="#12665d",width=3)
                dot(path[-1],"#cf7216",6)
            dot(nav["position"],"#c54150",6)
            phase = {"idle":"на базе","moving":"в пути","arrived":"прибыл","stopped":"остановлен"}[nav["state"]]
            self.position.configure(text=f"Симуляция · {rooms.get(nav['room_id'],'')} {nav['position']} · {phase}"
                                    + (f" · выбрано {self.point}" if self.point else ""))
        except (OSError,ValueError,KeyError,sqlite3.Error):
            self.version = None
            self.position.configure(text="Нет доступной карты. Откройте редактор.")

    def build_journal(self):
        bar = ttk.Frame(self.journal)
        bar.pack(fill="x",pady=(0,10))
        self.query = ttk.Entry(bar)
        self.query.pack(side="left",expand=True,fill="x")
        self.query.bind("<Return>",lambda _:self.search())
        self.interest = tk.BooleanVar()
        ttk.Checkbutton(bar,text="В фокусе",variable=self.interest,command=self.search).pack(side="left",padx=12)
        ttk.Button(bar,text="Найти",command=self.search).pack(side="right")
        self.entries = logbox(self.journal)
        self.entries.pack(fill="both",expand=True)

    def search(self):
        try:
            rows = observations.find(self.query.get(),interested=self.interest.get(),limit=30)["entries"]
            lines = []
            for row in rows:
                date = datetime.fromisoformat(row["observed_at"] or row["recorded_at"]).astimezone()
                lines.extend([f"{date:%d.%m %H:%M}   {row['subject']}   ·   {row['place']}   ·   {row['source']}",
                              row["text"]])
                lines.extend("Уточнение: "+item["text"] for item in row["corrections"])
                lines.append("")
            display(self.entries,"\n".join(lines) or "Записей нет")
        except (ValueError,OSError,sqlite3.Error):
            display(self.entries,"Не удалось прочитать журнал или запрос слишком длинный")

    def tab_changed(self,event):
        if self.tabs.select()==str(self.profile_tab):
            self.profile.load()
        if self.tabs.select()==str(self.journal):
            self.search()
        if self.tabs.select()==str(self.map):
            self.draw()
        if self.tabs.select()==str(self.settings) and self.connected():
            self.configure()

    def refresh(self):
        if self.closing:
            return
        camera,mic = self.activity()
        self.lights.configure(text="   ·   ".join([
            "Камера: работа" if camera else "Камера: пауза",
            "Автослух: вкл" if mic else "Автослух: выкл",
            self.lego.indicator(),
            "MCP: связь" if self.connected() else "MCP: нет связи"]))
        try:
            self.inspect()
        except phone_chat.ERRORS:
            self.state.configure(text="Сеанс недоступен. Проверьте подключение.")
        if self.tabs.select()==str(self.map):
            self.draw()
        self.root.after(1000,self.refresh)

    def end_activity(self):
        if self.server and self.ended:
            return
        self.ended = True
        self.copy.grid_remove()
        if self.first_turn:
            self.first_turn.cancel()
            self.first_turn = None
        self.halt()
        self.lego.disconnect()
        self.hide_code()
        self.settings_ready(False)
        routes = set()
        if self.route:
            routes.add(self.route)
        if self.service:
            self.service.allow_shots(None)
            self.service.expires = 0
            if self.service.session:
                try:
                    with phone_chat.database() as db:
                        routes.update(r[0] for r in db.execute(
                            "SELECT route FROM coordination_routes WHERE owner=?",(self.service.owner,)))
                    phone_chat.renew(self.service.owner,0)
                except phone_chat.ERRORS:
                    self.state.configure(text="Не удалось подтвердить остановку канала")
        for route in routes:
            virtual_nav.navigate("stop",expected_route=route)
        self.route = None
        if self.editor:
            self.editor.shutdown()
            self.thread.join(1)
            self.editor.server_close()
            self.editor = None

    def stop(self):
        if self.server and not self.server.done() and not self.server.cancelling():
            self.server.cancel()
        self.end_activity()

    def close(self):
        self.closing = True
        self.stop()
        self.lego.close()
        self.loop.run_until_complete(self.shutdown())
        if self.server and not self.server.done():
            self.loop.run_until_complete(asyncio.gather(self.server,return_exceptions=True))
        pending = asyncio.all_tasks(self.loop)
        for task in pending:
            task.cancel()
        if pending:
            self.loop.run_until_complete(asyncio.gather(*pending,return_exceptions=True))
        self.root.destroy()


def main():
    root = tk.Tk()
    loop = asyncio.new_event_loop()
    Center(root,loop)
    def tick():
        loop.call_soon(loop.stop)
        loop.run_forever()
        root.after(20,tick)
    tick()
    root.mainloop()
    loop.close()


if __name__=="__main__":
    main()
