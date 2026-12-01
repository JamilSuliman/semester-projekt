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
BROKER_IP = "192.168.0.159"   # IP address of the Raspberry Pi
PORT = 1883

# Names from the Zigbee2MQTT website (Devices page)
TEMP = "temp_sensor"
MOTION = "motion_sensor"
BUTTON = "hue_switch"
BULB = "hue_bulb"             # (keep the bulb last)

# Zigbee2MQTT name -> text shown in the window
names = {TEMP: "Temperatur", BUTTON: "Knap", MOTION: "Bevægelse", BULB: "Lampe"}

# The colors the button uses (hex codes, and "white" = the normal warm white)
COLORS = ["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "white"]

# Color temperatures for "many clicks" (153 = cold white ... 500 = warm white)
TEMPERATURES = [500, 400, 300, 200, 153]

BG, WHITE, BORDER = "#f2f4f8", "#ffffff", "#d0d5dd"
DARK, GREY, BLUE, RED, LIGHT = "#1f2933", "#667085", "#3366cc", "#d64545", "#e4e7ec"
FONT = "Segoe UI"
BOLD = (FONT, 10, "bold")

connected = False   # contact with the MQTT broker on the Raspberry Pi
pi_ok = True        # Zigbee2MQTT is running on the Pi
table_ids = []      # database id of every line in the data table
motion_turned_on = False   # did the motion sensor turn the lamp on?
party_on = False
color_index = 0
temp_index = 0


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
    rows = run_sql("SELECT id, time, device, value FROM data ORDER BY id DESC LIMIT 50")
    table.delete(0, "end")
    table_ids.clear()
    for row in rows:  # row = (id, time, device, value)
        table.insert("end", f"{row[1][11:16]:<8}{row[2]:<13}{row[3]}")
        table_ids.append(row[0])
    home_table.delete(0, "end")
    for row in rows[:8]:
        home_table.insert("end", f"{row[1][11:16]:<8}{row[2]}: {row[3]}")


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


def show_data(name, data):
    text = None
    if name == TEMP and "temperature" in data:
        text = str(data["temperature"]) + " °C"
    elif name == MOTION and "occupancy" in data:
        text = "Ja" if data["occupancy"] else "Nej"
        motion_changed(data["occupancy"])
    elif name == BULB and "state" in data:
        text = "Tændt" if data["state"] == "ON" else "Slukket"
        bulb_button.config(text="Sluk lampe" if data["state"] == "ON" else "Tænd lampe")
    elif name == BUTTON and data.get("action"):
        cards[BUTTON][0].config(text=data["action"])
        home_tiles[BUTTON].config(text="Knap: " + data["action"])
        add_event("Knap: " + data["action"])
        button_pressed(data["action"])

    value_label, badge = cards[name]
    if badge.cget("text") == "Ukendt":
        set_badge(badge, "Online")  # we got a message, so the device is alive
    if text is None or text == value_label.cget("text"):
        return  # nothing new
    value_label.config(text=text)
    home_tiles[name].config(text=names[name] + ": " + text)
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
    add_event("Lampe: Kommando sendt")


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
    show_page(home_page, "520x680")


def show_advanced():
    show_page(advanced_page, "980x640")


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

root = tk.Tk()
root.title("Smart Home")
root.configure(bg=BG)
root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)

# Two pages on top of each other. show_page brings one of them to the front.
home_page = tk.Frame(root, bg=BG)
advanced_page = tk.Frame(root, bg=BG)
home_page.grid(row=0, column=0, sticky="nsew")
advanced_page.grid(row=0, column=0, sticky="nsew")

# ===== Start page: Home =====

home_warning = tk.Label(home_page, anchor="w", justify="left", wraplength=470, padx=14, pady=10,
                        font=BOLD)
home_warning.pack(side="bottom", fill="x", padx=16, pady=(6, 14))
make_button(home_page, "Avanceret", show_advanced, LIGHT, DARK).place(relx=1.0, x=-16, y=14, anchor="ne")
tk.Label(home_page, text="Home", bg=BG, fg=DARK, font=(FONT, 26, "bold")).pack(pady=(46, 14))

# Four tiles. The lamp tile is a button: click it to turn the lamp on or off.
tiles = tk.Frame(home_page, bg=BG)
tiles.pack()
home_tiles = {}  # device name -> the tile
for position, name in enumerate((TEMP, BUTTON, BULB, MOTION)):
    if name == BULB:
        tile = tk.Button(tiles, command=toggle_bulb, cursor="hand2", activebackground=LIGHT)
    else:
        tile = tk.Label(tiles)
    tile.config(text=names[name] + ": --", bg=WHITE, fg=DARK, font=(FONT, 13, "bold"), width=17,
                pady=22, relief="solid", bd=1)
    tile.grid(row=position // 2, column=position % 2, padx=8, pady=8, sticky="nsew")
    tiles.columnconfigure(position % 2, uniform="tiles")  # all tiles the same size
    tiles.rowconfigure(position // 2, uniform="tiles")
    home_tiles[name] = tile
home_tiles[TEMP].config(fg=RED)
tk.Label(home_page, text="Tryk på Lampe for at tænde eller slukke", bg=BG, fg=GREY).pack()

data_box = tk.Frame(home_page, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                    padx=12, pady=10)
data_box.pack(fill="both", expand=True, padx=16, pady=(14, 0))
tk.Label(data_box, text=f"{'Tid':<8}Data", bg=WHITE, fg=GREY, font=("Consolas", 10, "bold"),
         anchor="w").pack(fill="x")
home_table = tk.Listbox(data_box, font=("Consolas", 10), bd=0, highlightthickness=0, height=6)
home_table.pack(fill="both", expand=True)

# ===== Advanced page: System oversigt =====

advanced_page.columnconfigure(0, weight=1)
advanced_page.rowconfigure(3, weight=1)

header = tk.Frame(advanced_page, bg=BG)
header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
header.columnconfigure(0, weight=1)
tk.Label(header, text="Smart Home - System oversigt", bg=BG, fg=DARK,
         font=(FONT, 15, "bold")).grid(row=0, column=0, sticky="w")
pi_pill = tk.Label(header, font=BOLD, padx=12, pady=5)
pi_pill.grid(row=0, column=1, padx=4)
mqtt_pill = tk.Label(header, font=BOLD, padx=12, pady=5)
mqtt_pill.grid(row=0, column=2)
make_button(header, "Tilbage", show_home, LIGHT, DARK).grid(row=0, column=3, padx=(10, 0))

tk.Label(advanced_page, text="Aktuel status", bg=BG, fg=DARK, font=(FONT, 12, "bold")).grid(
    row=1, column=0, sticky="w", padx=16)
cards = {}  # device name -> (value label, badge label)
cards_frame = tk.Frame(advanced_page, bg=BG)
cards_frame.grid(row=2, column=0, sticky="ew", padx=11, pady=6)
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

# The last card is the lamp card: add buttons to it
bulb_buttons = tk.Frame(card, bg=WHITE)
bulb_buttons.pack(anchor="w", pady=(10, 0))
bulb_button = make_button(bulb_buttons, "Tænd lampe", toggle_bulb)
bulb_button.pack(side="left")
make_button(bulb_buttons, "Farve", pick_color, LIGHT, DARK).pack(side="left", padx=(6, 0))

middle = tk.Frame(advanced_page, bg=BG)
middle.grid(row=3, column=0, sticky="nsew", padx=11, pady=6)
middle.rowconfigure(0, weight=1)
panels = []
for column, title in enumerate(["Indsamlede data", "Seneste hændelser"]):
    panel = tk.Frame(middle, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                     padx=12, pady=10)
    panel.grid(row=0, column=column, sticky="nsew", padx=5)
    middle.columnconfigure(column, weight=1, uniform="panels")
    tk.Label(panel, text=title, bg=WHITE, fg=DARK, font=(FONT, 12, "bold")).pack(anchor="w", pady=(0, 8))
    panels.append(panel)
data_panel, event_panel = panels

buttons = tk.Frame(data_panel, bg=WHITE)
buttons.pack(side="bottom", fill="x", pady=(8, 0))
make_button(buttons, "Opdater", refresh_table).pack(side="left")
make_button(buttons, "Slet valgte", delete_selected, LIGHT, DARK).pack(side="left", padx=(6, 0))
tk.Label(data_panel, text=f"{'Tid':<8}{'Sensor':<13}Værdi", bg=WHITE, fg=GREY,
         font=("Consolas", 10, "bold"), anchor="w").pack(fill="x")
table = tk.Listbox(data_panel, font=("Consolas", 10), bd=0, highlightthickness=0,
                   selectmode="extended")
table.pack(fill="both", expand=True)
events_list = tk.Listbox(event_panel, font=(FONT, 10), bd=0, highlightthickness=0)
events_list.pack(fill="both", expand=True)

warning = tk.Label(advanced_page, anchor="w", justify="left", padx=14, pady=10, font=BOLD)
warning.grid(row=4, column=0, sticky="ew", padx=16, pady=(6, 14))

# ---------- Start ----------

# Show the newest saved values, so the cards are not empty when the program starts
for name in names:
    rows = run_sql("SELECT value FROM data WHERE device = ? ORDER BY id DESC LIMIT 1", (names[name],))
    if rows:
        cards[name][0].config(text=rows[0][0])
        home_tiles[name].config(text=names[name] + ": " + rows[0][0])
refresh_table()
for row in run_sql("SELECT time, message FROM events ORDER BY id DESC LIMIT 50"):
    events_list.insert("end", row[0][11:] + "   " + row[1])
update_status()
show_home()

if __name__ == "__main__":
    root.protocol("WM_DELETE_WINDOW", close)
    client.connect_async(BROKER_IP, PORT)  # opens the window even if the Pi is off
    client.loop_start()                    # keeps listening in the background
    root.mainloop()
