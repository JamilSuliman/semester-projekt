"""Smart Home - simple version.

Shows the sensors, controls the Hue bulb, saves data in a database
and writes events to a log file.

Run:    python smarthome.py       (the Raspberry Pi must be on)
Needs:  pip install paho-mqtt
"""

import json
import sqlite3
import tkinter as tk
from datetime import datetime
from tkinter import colorchooser, messagebox

import paho.mqtt.client as mqtt

# ---------- Settings: change these ----------
TITLE = "Min Smart Home"
BROKER_IP = "192.168.0.159"   # IP address of the Raspberry Pi
PORT = 1883

# Names from the Zigbee2MQTT website (Devices page)
TEMP = "temp_sensor"
MOTION = "motion_sensor"      # the motion sensor
BUTTON = "hue_switch"         # the Zigbee button
BULB = "hue_bulb"             # (keep the bulb last)

# Name of every device as shown in the window
names = {TEMP: "Temperatur", MOTION: "Bevægelse", BUTTON: "Knap", BULB: "Pære"}

# The colors the button uses (hex codes, and "white" = the normal warm white)
COLORS = ["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "white"]

# Color temperatures for "many clicks" (153 = cold white ... 500 = warm white)
TEMPERATURES = [500, 400, 300, 200, 153]

# Colors and fonts
BG, WHITE, BORDER = "#f2f4f8", "#ffffff", "#d0d5dd"
DARK, GREY, BLUE, RED, LIGHT = "#1f2933", "#667085", "#3366cc", "#d64545", "#e4e7ec"
FONT = "Segoe UI"
BOLD = (FONT, 10, "bold")

# What the program remembers
connected = False   # contact with the MQTT broker on the Raspberry Pi
pi_ok = True        # Zigbee2MQTT is running on the Pi
table_ids = []      # database id of every line in the data table
motion_turned_on = False   # did the motion sensor turn the lamp on?
party_on = False           # is party mode running?
color_index = 0            # which color in COLORS is next
temp_index = 0             # which temperature in TEMPERATURES is next


# ---------- Database and log file ----------

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def run_sql(sql, values=()):
    # Opens the database, runs one command, closes it again
    db = sqlite3.connect("smarthome.db")
    rows = db.execute(sql, values).fetchall()
    db.commit()
    db.close()
    return rows


run_sql("CREATE TABLE IF NOT EXISTS data (id INTEGER PRIMARY KEY, time TEXT, device TEXT, value TEXT)")
run_sql("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, message TEXT)")


def add_event(text):
    # Save in the database, in the log file and show it in the window
    time = now()
    run_sql("INSERT INTO events (time, message) VALUES (?, ?)", (time, text))
    with open("smarthome.log", "a", encoding="utf-8") as log_file:
        log_file.write(time + "  " + text + "\n")
    events_list.insert(0, time[11:] + "   " + text)


def refresh_table():
    table.delete(0, "end")
    table_ids.clear()
    for row in run_sql("SELECT id, time, device, value FROM data ORDER BY id DESC LIMIT 50"):
        table.insert("end", f"{row[1][11:16]:<8}{row[2]:<13}{row[3]}")
        table_ids.append(row[0])


def delete_selected():
    for index in table.curselection():
        run_sql("DELETE FROM data WHERE id = ?", (table_ids[index],))
    refresh_table()


# ---------- Update the window ----------

def set_badge(label, text):
    if "Ikke" in text or text == "Offline":
        colors = ("#fde0e0", "#b42323")   # red
    elif text == "Ukendt":
        colors = (LIGHT, GREY)            # grey
    else:
        colors = ("#d6f5df", "#1e7a3c")   # green
    label.config(text=text, bg=colors[0], fg=colors[1])


def update_status():
    set_badge(mqtt_pill, "MQTT: Forbundet" if connected else "MQTT: Ikke forbundet")
    set_badge(pi_pill, "Raspberry Pi: Forbundet" if connected and pi_ok else "Raspberry Pi: Ikke forbundet")

    # The warning bar at the bottom
    problems = ""
    if not connected:
        problems = "Ingen forbindelse til Raspberry Pi. "
    for name in names:
        if cards[name][1].cget("text") == "Offline":
            problems += names[name] + " har mistet forbindelsen. "
    if problems:
        text, bg, fg = "⚠ Offline-advarsel: " + problems, "#fff4cc", "#8a5a00"
    else:
        text, bg, fg = "⚠ Offline-advarsel: Ingen advarsler", "#d6f5df", "#1e7a3c"
    warning.config(text=text, bg=bg, fg=fg)
    home_warning.config(text=text, bg=bg, fg=fg)


def show_lamp(is_on):
    # The start page: the status text and the text on the lamp button
    home_lamp.config(text="Pære: " + ("Tændt" if is_on else "Slukket"))
    lamp_button.config(text="Sluk" if is_on else "Tænd")


def show_data(name, data):
    # Find the text to show on the card
    text = None
    if name == TEMP and "temperature" in data:
        text = str(data["temperature"]) + " °C"
        home_temp.config(text="Temp: " + text)
    elif name == MOTION and "occupancy" in data:
        text = "Bevægelse" if data["occupancy"] else "Ingen bevægelse"
        motion_changed(data["occupancy"])
    elif name == BULB and "state" in data:
        text = "Tændt" if data["state"] == "ON" else "Slukket"
        bulb_button.config(text="Sluk pære" if data["state"] == "ON" else "Tænd pære")
        show_lamp(data["state"] == "ON")
    elif name == BUTTON and data.get("action"):
        cards[BUTTON][0].config(text=data["action"])
        add_event("Knap: " + data["action"])
        button_pressed(data["action"])

    value_label, badge = cards[name]
    if badge.cget("text") == "Ukendt":
        set_badge(badge, "Online")  # we got a message, so the device is alive
    if text is None or text == value_label.cget("text"):
        return  # nothing new
    value_label.config(text=text)
    add_event(names[name] + ": " + text)
    if name != BULB:
        run_sql("INSERT INTO data (time, device, value) VALUES (?, ?, ?)", (now(), names[name], text))
        refresh_table()
    update_status()


# ---------- MQTT ----------

def on_connect(client, userdata, flags, reason_code, properties):
    global connected
    if reason_code != 0:
        return
    connected = True
    client.subscribe("zigbee2mqtt/bridge/state")
    for name in names:
        client.subscribe("zigbee2mqtt/" + name)
        client.subscribe("zigbee2mqtt/" + name + "/availability")
    client.publish("zigbee2mqtt/" + BULB + "/get", json.dumps({"state": ""}))  # ask for the bulb state
    add_event("MQTT: Forbundet")
    update_status()


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    global connected
    connected = False
    add_event("MQTT: Mistede forbindelsen")
    update_status()


def on_message(client, userdata, msg):
    global pi_ok
    text = msg.payload.decode()
    parts = msg.topic.split("/")  # zigbee2mqtt / name / (availability)

    if msg.topic == "zigbee2mqtt/bridge/state":
        pi_ok = "online" in text
        add_event("Zigbee2MQTT: " + ("Online" if pi_ok else "Offline"))
        update_status()
    elif parts[1] in names and len(parts) == 3:  # availability
        new = "Online" if "online" in text else "Offline"
        if cards[parts[1]][1].cget("text") != new:
            add_event(names[parts[1]] + ": " + new)
        set_badge(cards[parts[1]][1], new)
        update_status()
    elif parts[1] in names and len(parts) == 2:  # data from a device
        try:
            show_data(parts[1], json.loads(text))
        except ValueError:
            pass  # not valid data, ignore


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_disconnect = on_disconnect
client.on_message = on_message


# ---------- Buttons ----------

def send_to_bulb(command):
    if not connected:
        messagebox.showerror("Ingen forbindelse", "Ingen forbindelse til Raspberry Pi.")
        return
    client.publish("zigbee2mqtt/" + BULB + "/set", json.dumps(command))
    add_event("Pære: Kommando sendt")


def motion_changed(motion):
    global motion_turned_on
    if motion and cards[BULB][0].cget("text") != "Tændt":  # motion, and the lamp is off
        send_to_bulb({"state": "ON"})
        motion_turned_on = True
    elif not motion and motion_turned_on:                  # the motion is over
        send_to_bulb({"state": "OFF"})
        motion_turned_on = False


def color_command(color):
    if color == "white":
        return {"state": "ON", "color_temp": 370}  # normal warm white
    return {"state": "ON", "color": {"hex": color}}


def button_pressed(action):
    global party_on, color_index, temp_index
    party_on = False  # every click stops party mode
    if action == "single":        # 1 click: turn on the lamp
        send_to_bulb({"state": "ON"})
    elif action == "double":      # 2 clicks: next color (the last one is white)
        color_index += 1
        send_to_bulb(color_command(COLORS[color_index % len(COLORS)]))
    elif action == "triple":      # 3 clicks: turn off the lamp
        send_to_bulb({"state": "OFF"})
    elif action == "quadruple":   # 4 clicks: party mode
        party_on = True
        party_step()
    elif action == "many":        # many clicks: next color temperature
        temp_index += 1
        send_to_bulb({"state": "ON", "color_temp": TEMPERATURES[temp_index % len(TEMPERATURES)]})


def party_step():
    global color_index
    if party_on:
        color_index += 1
        command = color_command(COLORS[color_index % len(COLORS)])
        client.publish("zigbee2mqtt/" + BULB + "/set", json.dumps(command))
        root.after(1000, party_step)  # again in 1 second


def toggle_bulb():
    send_to_bulb({"state": "TOGGLE"})  # TOGGLE = on if off, off if on


def show_page(page, size):
    root.geometry(size)
    page.tkraise()  # bring the page to the front


def show_home():
    show_page(home_page, "480x620")


def show_data_page():
    show_page(data_page, "480x620")


def show_log_page():
    show_page(log_page, "480x620")


def show_advanced():
    show_page(advanced_page, "980x420")


def pick_color():
    rgb, hex_color = colorchooser.askcolor(title="Vælg farve")
    if hex_color:  # empty if the user pressed Cancel
        send_to_bulb({"state": "ON", "color": {"hex": hex_color}})


def close():
    client.disconnect()
    root.destroy()


def make_button(parent, text, command, bg=BLUE, fg="white"):
    return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, relief="flat",
                     font=BOLD, padx=12, pady=5)


# ---------- Build the window ----------

def make_page(page, title):
    # A small page: a title with a "Tilbage" button, and a white panel below it
    top = tk.Frame(page, bg=BG)
    top.pack(fill="x", padx=16, pady=(14, 6))
    tk.Label(top, text=title, bg=BG, fg=DARK, font=(FONT, 20, "bold")).pack(side="left")
    make_button(top, "Tilbage", show_home, LIGHT, DARK).pack(side="right")
    panel = tk.Frame(page, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                     padx=12, pady=10)
    panel.pack(fill="both", expand=True, padx=16, pady=(0, 16))
    return panel


root = tk.Tk()
root.title("Smart Home")
root.configure(bg=BG)
root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)

# Four pages on top of each other. show_page brings one of them to the front.
home_page = tk.Frame(root, bg=BG)
data_page = tk.Frame(root, bg=BG)
log_page = tk.Frame(root, bg=BG)
advanced_page = tk.Frame(root, bg=BG)
for page in (home_page, data_page, log_page, advanced_page):
    page.grid(row=0, column=0, sticky="nsew")

# ===== Start page =====

home_warning = tk.Label(home_page, anchor="w", justify="left", padx=14, pady=10, font=BOLD)
home_warning.pack(side="bottom", fill="x", padx=16, pady=(6, 14))
make_button(home_page, "Avanceret", show_advanced, LIGHT, DARK).place(relx=1.0, x=-16, y=14, anchor="ne")

home_box = tk.Frame(home_page, bg=BG)
home_box.pack(expand=True)
tk.Label(home_box, text=TITLE, bg=BG, fg=DARK, font=(FONT, 26, "bold")).pack(pady=(0, 18))

tk.Label(home_box, text="Aktuel status", bg=BG, fg=GREY, font=(FONT, 12)).pack(anchor="w")
status_card = tk.Frame(home_box, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                       padx=24, pady=14)
status_card.pack(fill="x", pady=(4, 18))
home_temp = tk.Label(status_card, text="Temp: --", bg=WHITE, fg=RED, font=(FONT, 18, "bold"), anchor="w")
home_temp.pack(fill="x")
home_lamp = tk.Label(status_card, text="Pære: --", bg=WHITE, fg=DARK, font=(FONT, 18, "bold"), anchor="w")
home_lamp.pack(fill="x")

lamp_row = tk.Frame(home_box, bg=BG)
lamp_row.pack(pady=(0, 14))
tk.Label(lamp_row, text="Lampe", bg=WHITE, fg=DARK, font=(FONT, 14, "bold"), padx=26, pady=10,
         highlightbackground=BORDER, highlightthickness=1).pack(side="left")
tk.Label(lamp_row, text=":", bg=BG, fg=DARK, font=(FONT, 14, "bold")).pack(side="left", padx=12)
lamp_button = make_button(lamp_row, "Tænd", toggle_bulb)
lamp_button.config(font=(FONT, 14, "bold"), padx=26, pady=10)
lamp_button.pack(side="left")

nav_row = tk.Frame(home_box, bg=BG)
nav_row.pack()
for button_text, target in (("Data", show_data_page), ("Log", show_log_page)):
    nav_button = make_button(nav_row, button_text, target, WHITE, DARK)
    nav_button.config(font=(FONT, 14, "bold"), padx=34, pady=10, relief="solid", bd=1)
    nav_button.pack(side="left", padx=8)

# ===== Data page =====

data_panel = make_page(data_page, "Data")
buttons = tk.Frame(data_panel, bg=WHITE)
buttons.pack(side="bottom", fill="x", pady=(8, 0))
make_button(buttons, "Opdater", refresh_table).pack(side="left")
make_button(buttons, "Slet valgte", delete_selected, LIGHT, DARK).pack(side="left", padx=(6, 0))
tk.Label(data_panel, text=f"{'Tid':<8}{'Enhed':<13}Værdi", bg=WHITE, fg=GREY,
         font=("Consolas", 10, "bold"), anchor="w").pack(fill="x")
table = tk.Listbox(data_panel, font=("Consolas", 10), bd=0, highlightthickness=0,
                   selectmode="extended")
table.pack(fill="both", expand=True)

# ===== Log page =====

event_panel = make_page(log_page, "Log")
events_list = tk.Listbox(event_panel, font=(FONT, 10), bd=0, highlightthickness=0)
events_list.pack(fill="both", expand=True)

# ===== Advanced page: status badges and one card for each device =====

advanced_page.columnconfigure(0, weight=1)
advanced_page.rowconfigure(2, weight=1)

# Top: title and two status badges
header = tk.Frame(advanced_page, bg=BG)
header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
header.columnconfigure(0, weight=1)
tk.Label(header, text=TITLE, bg=BG, fg=DARK, font=(FONT, 20, "bold")).grid(row=0, column=0, sticky="w")
tk.Label(header, text="Overblik over sensorer og enheder", bg=BG, fg=GREY).grid(row=1, column=0, sticky="w")
pills = tk.Frame(header, bg=BG)
pills.grid(row=0, column=1, rowspan=2)
pi_pill = tk.Label(pills, font=BOLD, padx=12, pady=5)
pi_pill.pack(side="left", padx=4)
mqtt_pill = tk.Label(pills, font=BOLD, padx=12, pady=5)
mqtt_pill.pack(side="left")
make_button(header, "Tilbage", show_home, LIGHT, DARK).grid(row=0, column=2, rowspan=2, padx=(10, 0))

# Four cards: one for each device
cards = {}  # device name -> (value label, badge label)
cards_frame = tk.Frame(advanced_page, bg=BG)
cards_frame.grid(row=1, column=0, sticky="ew", padx=11, pady=6)
for column, name in enumerate(names):
    card = tk.Frame(cards_frame, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                    padx=14, pady=12)
    card.grid(row=0, column=column, sticky="nsew", padx=5)
    cards_frame.columnconfigure(column, weight=1, uniform="cards")
    tk.Label(card, text=names[name], bg=WHITE, fg=GREY).pack(anchor="w")
    value_label = tk.Label(card, text="--", bg=WHITE, fg=DARK, font=(FONT, 15, "bold"))
    value_label.pack(anchor="w", pady=6)
    badge = tk.Label(card, font=(FONT, 9, "bold"), padx=10, pady=2)
    badge.pack(anchor="w")
    set_badge(badge, "Ukendt")
    cards[name] = (value_label, badge)
cards[TEMP][0].config(fg=RED)

# The last card is the bulb card: add buttons to it
bulb_buttons = tk.Frame(card, bg=WHITE)
bulb_buttons.pack(anchor="w", pady=(10, 0))
bulb_button = make_button(bulb_buttons, "Tænd pære", toggle_bulb)
bulb_button.pack(side="left")
make_button(bulb_buttons, "Farve", pick_color, LIGHT, DARK).pack(side="left", padx=(6, 0))

# Bottom: warning bar
warning = tk.Label(advanced_page, anchor="w", justify="left", padx=14, pady=10, font=BOLD)
warning.grid(row=3, column=0, sticky="ew", padx=16, pady=(6, 14))

# ---------- Start ----------

# Show the newest saved values, so the cards are not empty when the program starts
for name in names:
    rows = run_sql("SELECT value FROM data WHERE device = ? ORDER BY id DESC LIMIT 1", (names[name],))
    if rows:
        cards[name][0].config(text=rows[0][0])
        if name == TEMP:
            home_temp.config(text="Temp: " + rows[0][0])
refresh_table()
for row in run_sql("SELECT time, message FROM events ORDER BY id DESC LIMIT 50"):
    events_list.insert("end", row[0][11:] + "   " + row[1])
update_status()
show_home()  # start on the start page

if __name__ == "__main__":
    root.protocol("WM_DELETE_WINDOW", close)
    client.connect_async(BROKER_IP, PORT)  # opens the window even if the Pi is off
    client.loop_start()                    # keeps listening in the background
    root.mainloop()
