"""Local presets. Editing a preset never changes the active channel."""
import tkinter as tk
from tkinter import ttk
from uuid import UUID

from . import hearing, phone_chat as chat, profiles


class ProfilePanel:
    def __init__(self,center,page):
        self.center = center
        self.tid = None
        self.top = ttk.Label(page,wraplength=740)
        self.top.pack(anchor="w",pady=6)
        self.flags = {}
        self.controls = {}
        for key,label in (
                ("wait","Ожидать события до 30 минут"),
                ("auto_start","Запросить первый ход Codex при подключении (расход токенов, доступ к MCP)"),
                ("shots","Разрешить кнопку «Снимай» на телефоне"),
                ("scenes","Передавать описания и разрешённые миниатюры в чат"),
                ("vision","Начинать автосъёмку с Qwen без архива и журнала описаний")):
            var = self.flags[key] = tk.BooleanVar()
            box = self.controls[key] = ttk.Checkbutton(page,text=label,variable=var)
            box.pack(anchor="w",pady=3)
        form = ttk.Frame(page)
        form.pack(fill="x",pady=8)
        form.columnconfigure(1,weight=1)
        self.fields = {}
        for i,(key,label,values) in enumerate((
                ("wake_word","Обращение (одно слово)",None),
                ("min_interval","Минимальный интервал, с (1–3600)",None),
                ("max_pixels","Длинная сторона, до пикселей",(512,768,1024,1536,2048)),
                ("keep_minutes","Простой Whisper GPU, мин",(1,5,15,30)),
                ("output","Озвучка",list(center.outputs)))):
            ttk.Label(form,text=label).grid(row=i,column=0,sticky="w",padx=(0,12))
            var = self.fields[key] = tk.StringVar()
            widget = (ttk.Combobox(form,textvariable=var,values=values,state="readonly")
                      if values else ttk.Entry(form,textvariable=var))
            widget.grid(row=i,column=1,sticky="ew",pady=2)
        ttk.Button(page,text="Сохранить профиль",command=self.save).pack(anchor="w")
        self.status = ttk.Label(page,wraplength=730)
        self.status.pack(anchor="w",pady=5)

    def selected(self):
        choice = self.center.chat.get().strip()
        return str(UUID(self.center.options.get(choice,choice)))

    def load(self):
        self.tid = None
        self.status.configure(text="")
        try:
            tid = self.selected()
            with chat.database(create=True) as db:
                data = profiles.load(db,tid)
                data["wake_word"] = hearing.wake_word(tid,db)
            data["output"] = next(k for k,v in self.center.outputs.items() if v==data["output"])
            for key,var in self.fields.items():
                var.set(data[key])
            for key,var in self.flags.items():
                allowed = key=="shots" or tid==chat.wake_target()
                self.controls[key].configure(state="normal" if allowed else "disabled")
                var.set(allowed and data[key])
            self.top.configure(text=f"{tid} · При следующем подключении телефона")
            self.tid = tid
            if data["target"] and data["target"]!=chat.perception.target():
                self.status.configure(text="Камера изменилась. Для новой камеры выберите разрешения заново.")
                for key in ("shots","scenes","vision"):
                    self.flags[key].set(False)
                if self.center.outputs[data["output"]]=="redmi":
                    self.fields["output"].set(next(iter(self.center.outputs)))
        except (StopIteration,*chat.ERRORS):
            self.top.configure(text="Выберите чат на вкладке «Сеанс».")

    def save(self):
        try:
            if not self.tid or self.selected()!=self.tid:
                raise ValueError
            data = {k:v.get() for k,v in self.flags.items()}
            data.update({k:v.get().strip() for k,v in self.fields.items()})
            data["output"] = self.center.outputs[data["output"]]
            for k in ("min_interval","max_pixels","keep_minutes"):
                data[k] = int(data[k])
            data["wait"] |= data["auto_start"]
            data["scenes"] |= data["vision"]
            if (data["wait"] or data["scenes"]) and self.tid!=chat.wake_target():
                raise ValueError
            data["target"] = None
            if data["shots"] or data["scenes"] or data["output"]=="redmi":
                data["target"] = chat.perception.target()
                if not data["target"]:
                    self.status.configure(text="Сначала разрешите агентам доступ к сохранённой камере.")
                    return
            with chat.database(create=True) as db:
                profiles.save(db,self.tid,self.center.chat.get(),data)
            self.center.saved_chats()
            self.load()
            self.status.configure(text="Сохранено. Текущий сеанс не меняется.")
        except chat.ERRORS:
            self.status.configure(text="Проверьте чат, обращение (2–32 буквы) и интервал.")
