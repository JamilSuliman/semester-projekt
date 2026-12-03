"""Smart Home - simple version.

Shows the sensors, controls the Hue lamp, saves data in a database
and writes events to a log file.

Run:    python smarthome.py       (the Raspberry Pi must be on)
Needs:  pip install paho-mqtt matplotlib
"""

import json
import sqlite3
import tkinter as tk
from datetime import datetime
from tkinter import colorchooser, messagebox

import paho.mqtt.client as mqtt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # puts a graph inside tkinter
from matplotlib.figure import Figure

# ---------- Settings: change these ----------
BROKER_IP = "192.168.0.159"   # IP address of the Raspberry Pi
PORT = 1883

# Names from the Zigbee2MQTT website (Devices page)
TEMP = "temp_sensor"
BUTTON = "hue_switch"
MOTION = "motion_sensor"
BULB = "hue_bulb"

# Zigbee2MQTT name -> text shown in the window
names = {TEMP: "Temperatur", BUTTON: "Knap", MOTION: "Bevægelse", BULB: "Lampe"}

# The colors of the button (hex codes). "white" is the normal warm white.
COLORS = ["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "white"]

# Color temperatures for "many clicks" (153 = cold white ... 500 = warm white)
TEMPERATURES = [500, 400, 300, 200, 153]

# Room temperature levels: below WARM is good (green), from HOT it is too warm (red)
WARM = 23
HOT = 26
GOOD_COLOR = "#2e9e5b"     # green
MEDIUM_COLOR = "#d69e00"   # yellow
HIGH_COLOR = "#d64545"     # red

# Colors and fonts of the window
BG = "#f2f4f8"
WHITE = "#ffffff"
BORDER = "#d0d5dd"
DARK = "#1f2933"
GREY = "#667085"
BLUE = "#3366cc"
RED = "#d64545"
LIGHT = "#e4e7ec"
FONT = "Segoe UI"
BOLD = (FONT, 10, "bold")

# Badge colors: (background, text)
OK_COLORS = ("#d6f5df", "#1e7a3c")
ERROR_COLORS = ("#fde0e0", "#b42323")
WARNING_COLORS = ("#fff4cc", "#8a5a00")
UNKNOWN_COLORS = (LIGHT, GREY)

# What the program remembers
connected = False          # contact with the MQTT broker on the Raspberry Pi
motion_turned_on = False   # did the motion sensor turn the lamp on?
party_on = False
color_index = 0
temperature_index = 0
table_ids = []             # database id of every line in the data table
value_labels = {}          # device name -> the big text on its card
badges = {}                # device name -> its Online/Offline badge
home_tiles = {}            # device name -> its tile on the start page


# ---------- Database and log file ----------

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def clock(timestamp):
    return timestamp[11:]  # "2026-12-01 14:30:05" -> "14:30:05"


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
    events_list.insert(0, clock(time) + "   " + text)


def refresh_table():
    rows = run_sql("SELECT id, time, device, value FROM data ORDER BY id DESC LIMIT 50")
    table.delete(0, "end")
    home_table.delete(0, "end")
    table_ids.clear()
    for row_id, time, device, value in rows:
        table.insert("end", clock(time).ljust(10) + device.ljust(13) + value)
        table_ids.append(row_id)
    for row_id, time, device, value in rows[:8]:  # the start page shows the 8 newest
        home_table.insert("end", clock(time).ljust(10) + device + ": " + value)
    root.after_idle(draw_chart)  # matplotlib must draw in tkinter's own thread, not the MQTT thread


def delete_selected():
    for index in table.curselection():
        run_sql("DELETE FROM data WHERE id = ?", (table_ids[index],))
    refresh_table()


# ---------- Temperature colors and chart ----------

def level_color(degrees):
    if degrees >= HOT:
        return HIGH_COLOR
    elif degrees >= WARM:
        return MEDIUM_COLOR
    else:
        return GOOD_COLOR


def color_temperature(degrees):
    value_labels[TEMP].config(fg=level_color(degrees))
    home_tiles[TEMP].config(fg=level_color(degrees))


def draw_chart():
    # Line graph of the 12 newest temperature readings
    rows = run_sql("SELECT time, value FROM data WHERE device = ? ORDER BY id DESC LIMIT 12", (names[TEMP],))
    rows.reverse()  # oldest to the left

    times = []
    degrees = []
    point_colors = []
    for time, value in rows:
        number = float(value.split()[0])  # "22.5 °C" -> 22.5
        times.append(clock(time))
        degrees.append(number)
        point_colors.append(level_color(number))

    axes.clear()
    positions = range(len(degrees))  # 0, 1, 2 ... (two readings can have the same time)
    axes.plot(positions, degrees, color=GREY)
    axes.scatter(positions, degrees, color=point_colors, s=80, zorder=3)  # colored dots on top
    axes.axhline(WARM, color=MEDIUM_COLOR, linestyle="--")
    axes.axhline(HOT, color=HIGH_COLOR, linestyle="--")
    axes.set_xticks(positions, times, rotation=30)
    axes.set_ylabel("Temperatur (°C)")
    axes.grid(alpha=0.3)
    graph.draw_idle()  # redraw when tkinter is ready


# ---------- Update the window ----------

def color_label(label, text, colors):
    label.config(text=text, bg=colors[0], fg=colors[1])


def update_status():
    if connected:
        color_label(pi_pill, "Raspberry Pi: Forbundet", OK_COLORS)
        color_label(mqtt_pill, "MQTT: Forbundet", OK_COLORS)
    else:
        color_label(pi_pill, "Raspberry Pi: Ikke forbundet", ERROR_COLORS)
        color_label(mqtt_pill, "MQTT: Ikke forbundet", ERROR_COLORS)

    problems = ""
    if not connected:
        problems = "Ingen forbindelse til Raspberry Pi. "
    for name in names:
        if badges[name].cget("text") == "Offline":
            problems = problems + names[name] + " har mistet forbindelsen. "

    if problems == "":
        text = "⚠ Offline-advarsel: Ingen advarsler"
        colors = OK_COLORS
    else:
        text = "⚠ Offline-advarsel: " + problems
        colors = WARNING_COLORS
    color_label(warning, text, colors)
    color_label(home_warning, text, colors)


def show_value(name, text):
    # Shows a new value on the card and on the start page, and saves it
    if text == value_labels[name].cget("text"):
        return  # nothing new
    value_labels[name].config(text=text)
    home_tiles[name].config(text=names[name] + ": " + text)
    add_event(names[name] + ": " + text)
    if name != BULB:
        run_sql("INSERT INTO data (time, device, value) VALUES (?, ?, ?)", (now(), names[name], text))
        refresh_table()


# ---------- Handle messages from the devices ----------

def handle_temperature(data):
    if "temperature" in data:
        show_value(TEMP, str(data["temperature"]) + " °C")
        color_temperature(data["temperature"])


def handle_motion(data):
    if "occupancy" in data:
        if data["occupancy"]:
            show_value(MOTION, "Ja")
        else:
            show_value(MOTION, "Nej")
        motion_changed(data["occupancy"])


def handle_lamp(data):
    if "state" in data:
        if data["state"] == "ON":
            show_value(BULB, "Tændt")
            bulb_button.config(text="Sluk lampe")
        else:
            show_value(BULB, "Slukket")
            bulb_button.config(text="Tænd lampe")


def handle_button(data):
    action = data.get("action")
    if action:  # a click. (action is empty when nothing was clicked)
        value_labels[BUTTON].config(text=action)
        home_tiles[BUTTON].config(text="Knap: " + action)
        add_event("Knap: " + action)
        button_pressed(action)


def handle_data(name, text):
    try:
        data = json.loads(text)
    except ValueError:
        return  # not valid data, for example an empty message

    if badges[name].cget("text") == "Ukendt":
        color_label(badges[name], "Online", OK_COLORS)  # we got a message, so the device is alive

    if name == TEMP:
        handle_temperature(data)
    elif name == MOTION:
        handle_motion(data)
    elif name == BULB:
        handle_lamp(data)
    elif name == BUTTON:
        handle_button(data)


def handle_availability(name, text):
    if "offline" in text:
        status = "Offline"
        colors = ERROR_COLORS
    else:
        status = "Online"
        colors = OK_COLORS
    if badges[name].cget("text") != status:
        add_event(names[name] + ": " + status)
    color_label(badges[name], status, colors)


# ---------- MQTT ----------

def on_connect(client, userdata, flags, reason_code, properties):
    global connected
    if reason_code != 0:
        return
    connected = True
    for name in names:
        client.subscribe("zigbee2mqtt/" + name)
        client.subscribe("zigbee2mqtt/" + name + "/availability")
    client.publish("zigbee2mqtt/" + BULB + "/get", json.dumps({"state": ""}))  # ask for the lamp state
    add_event("MQTT: Forbundet")
    update_status()


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    global connected
    connected = False
    add_event("MQTT: Mistede forbindelsen")
    update_status()


def on_message(client, userdata, msg):
    text = msg.payload.decode()
    parts = msg.topic.split("/")  # "zigbee2mqtt/temp_sensor/availability" -> 3 parts
    name = parts[1]
    if name in names:
        if len(parts) == 3:
            handle_availability(name, text)
        else:
            handle_data(name, text)
    update_status()


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_disconnect = on_disconnect
client.on_message = on_message


# ---------- Control the lamp ----------

def send_to_bulb(command):
    if not connected:
        messagebox.showerror("Ingen forbindelse", "Ingen forbindelse til Raspberry Pi.")
        return
    client.publish("zigbee2mqtt/" + BULB + "/set", json.dumps(command))
    add_event("Lampe: Kommando sendt")


def toggle_bulb():
    send_to_bulb({"state": "TOGGLE"})  # TOGGLE = on if off, off if on


def next_color():
    global color_index
    color_index = color_index + 1
    if color_index >= len(COLORS):
        color_index = 0  # start over
    return COLORS[color_index]


def next_temperature():
    global temperature_index
    temperature_index = temperature_index + 1
    if temperature_index >= len(TEMPERATURES):
        temperature_index = 0
    return TEMPERATURES[temperature_index]


def color_command(color):
    if color == "white":
        return {"state": "ON", "color_temp": 370}  # normal warm white
    return {"state": "ON", "color": {"hex": color}}


def pick_color():
    rgb, hex_color = colorchooser.askcolor(title="Vælg farve")
    if hex_color:  # empty if the user pressed Cancel
        send_to_bulb({"state": "ON", "color": {"hex": hex_color}})


def motion_changed(motion):
    global motion_turned_on
    if motion and value_labels[BULB].cget("text") != "Tændt":  # motion, and the lamp is off
        send_to_bulb({"state": "ON"})
        motion_turned_on = True
    elif not motion and motion_turned_on:                      # the motion is over
        send_to_bulb({"state": "OFF"})
        motion_turned_on = False


def button_pressed(action):
    global party_on
    party_on = False  # every click stops party mode
    if action == "single":        # 1 click: turn on the lamp
        send_to_bulb({"state": "ON"})
    elif action == "double":      # 2 clicks: next color
        send_to_bulb(color_command(next_color()))
    elif action == "triple":      # 3 clicks: turn off the lamp
        send_to_bulb({"state": "OFF"})
    elif action == "quadruple":   # 4 clicks: party mode
        party_on = True
        party_step()
    elif action == "many":        # many clicks: next color temperature
        send_to_bulb({"state": "ON", "color_temp": next_temperature()})


def party_step():
    if party_on:
        command = color_command(next_color())
        client.publish("zigbee2mqtt/" + BULB + "/set", json.dumps(command))
        root.after(1000, party_step)  # again in 1 second


# ---------- Switch between the pages ----------

def show_page(page, size):
    root.geometry(size)
    page.tkraise()  # bring the page to the front


def show_home():
    show_page(home_page, "520x680")


def show_advanced():
    show_page(advanced_page, "980x640")


def show_chart():
    show_page(chart_page, "980x520")


def close():
    client.disconnect()
    root.destroy()


# ---------- Build the window ----------

root = tk.Tk()
root.title("Smart Home")
root.configure(bg=BG)
root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)

# Three pages on top of each other. show_page brings one of them to the front.
home_page = tk.Frame(root, bg=BG)
advanced_page = tk.Frame(root, bg=BG)
chart_page = tk.Frame(root, bg=BG)
home_page.grid(row=0, column=0, sticky="nsew")
advanced_page.grid(row=0, column=0, sticky="nsew")
chart_page.grid(row=0, column=0, sticky="nsew")


def make_button(parent, text, command, bg=BLUE, fg="white"):
    return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, relief="flat",
                     font=BOLD, padx=12, pady=5)


# ===== Start page: Home =====

home_warning = tk.Label(home_page, anchor="w", justify="left", wraplength=470, padx=14, pady=10,
                        font=BOLD)
home_warning.pack(side="bottom", fill="x", padx=16, pady=(6, 14))

top = tk.Frame(home_page, bg=BG)
top.pack(fill="x", padx=16, pady=(14, 0))
make_button(top, "Avanceret", show_advanced, LIGHT, DARK).pack(side="right")
tk.Label(home_page, text="Home", bg=BG, fg=DARK, font=(FONT, 26, "bold")).pack(pady=(10, 14))

tiles = tk.Frame(home_page, bg=BG)
tiles.pack()


def make_tile(row, column, name):
    if name == BULB:  # the lamp tile is a button: click it to turn the lamp on or off
        tile = tk.Button(tiles, command=toggle_bulb, cursor="hand2")
    else:
        tile = tk.Label(tiles)
    tile.config(text=names[name] + ": --", bg=WHITE, fg=DARK, font=(FONT, 13, "bold"),
                width=17, height=3, relief="solid", bd=1)
    tile.grid(row=row, column=column, padx=8, pady=8, sticky="nsew")
    tiles.columnconfigure(column, uniform="tiles")  # all tiles the same size
    tiles.rowconfigure(row, uniform="tiles")
    home_tiles[name] = tile


make_tile(0, 0, TEMP)
make_tile(0, 1, BUTTON)
make_tile(1, 0, BULB)
make_tile(1, 1, MOTION)
tk.Label(home_page, text="Tryk på Lampe for at tænde eller slukke", bg=BG, fg=GREY).pack()

data_box = tk.Frame(home_page, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                    padx=12, pady=10)
data_box.pack(fill="both", expand=True, padx=16, pady=(14, 0))
tk.Label(data_box, text="Tid".ljust(10) + "Data", bg=WHITE, fg=GREY, font=("Consolas", 10, "bold"),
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
cards_frame = tk.Frame(advanced_page, bg=BG)
cards_frame.grid(row=2, column=0, sticky="ew", padx=11, pady=6)


def make_card(column, name):
    card = tk.Frame(cards_frame, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                    padx=14, pady=12)
    card.grid(row=0, column=column, sticky="nsew", padx=5)
    cards_frame.columnconfigure(column, weight=1, uniform="cards")  # all cards the same width
    tk.Label(card, text=names[name], bg=WHITE, fg=GREY).pack(anchor="w")
    value_labels[name] = tk.Label(card, text="--", bg=WHITE, fg=DARK, font=(FONT, 15, "bold"))
    value_labels[name].pack(anchor="w", pady=6)
    badges[name] = tk.Label(card, font=(FONT, 9, "bold"), padx=10, pady=2)
    badges[name].pack(anchor="w")
    color_label(badges[name], "Ukendt", UNKNOWN_COLORS)
    return card


temp_card = make_card(0, TEMP)
chart_button = make_button(temp_card, "Vis diagram", show_chart)
chart_button.pack(anchor="w", pady=(10, 0))
make_card(1, BUTTON)
make_card(2, MOTION)
lamp_card = make_card(3, BULB)

bulb_buttons = tk.Frame(lamp_card, bg=WHITE)
bulb_buttons.pack(anchor="w", pady=(10, 0))
bulb_button = make_button(bulb_buttons, "Tænd lampe", toggle_bulb)
bulb_button.pack(side="left")
make_button(bulb_buttons, "Farve", pick_color, LIGHT, DARK).pack(side="left", padx=(6, 0))

middle = tk.Frame(advanced_page, bg=BG)
middle.grid(row=3, column=0, sticky="nsew", padx=11, pady=6)
middle.rowconfigure(0, weight=1)


def make_panel(column, title):
    panel = tk.Frame(middle, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                     padx=12, pady=10)
    panel.grid(row=0, column=column, sticky="nsew", padx=5)
    middle.columnconfigure(column, weight=1, uniform="panels")
    tk.Label(panel, text=title, bg=WHITE, fg=DARK, font=(FONT, 12, "bold")).pack(anchor="w", pady=(0, 8))
    return panel


data_panel = make_panel(0, "Indsamlede data")
event_panel = make_panel(1, "Seneste hændelser")

buttons = tk.Frame(data_panel, bg=WHITE)
buttons.pack(side="bottom", fill="x", pady=(8, 0))
make_button(buttons, "Opdater", refresh_table).pack(side="left")
make_button(buttons, "Slet valgte", delete_selected, LIGHT, DARK).pack(side="left", padx=(6, 0))
tk.Label(data_panel, text="Tid".ljust(10) + "Sensor".ljust(13) + "Værdi", bg=WHITE, fg=GREY,
         font=("Consolas", 10, "bold"), anchor="w").pack(fill="x")
table = tk.Listbox(data_panel, font=("Consolas", 10), bd=0, highlightthickness=0,
                   selectmode="extended")
table.pack(fill="both", expand=True)
events_list = tk.Listbox(event_panel, font=(FONT, 10), bd=0, highlightthickness=0)
events_list.pack(fill="both", expand=True)

warning = tk.Label(advanced_page, anchor="w", justify="left", padx=14, pady=10, font=BOLD)
warning.grid(row=4, column=0, sticky="ew", padx=16, pady=(6, 14))

# ===== Chart page: temperature =====

chart_top = tk.Frame(chart_page, bg=BG)
chart_top.pack(fill="x", padx=16, pady=(14, 6))
tk.Label(chart_top, text="Temperatur (seneste 12 målinger)", bg=BG, fg=DARK,
         font=(FONT, 15, "bold")).pack(side="left")
make_button(chart_top, "Tilbage", show_advanced, LIGHT, DARK).pack(side="right")

chart_box = tk.Frame(chart_page, bg=WHITE, highlightbackground=BORDER, highlightthickness=1,
                     padx=12, pady=8)
chart_box.pack(fill="x", padx=16)
legend = tk.Frame(chart_box, bg=WHITE)
legend.pack(fill="x")
tk.Label(legend, text=f"■ God (under {WARM} °C)", bg=WHITE, fg=GOOD_COLOR, font=BOLD).pack(side="left")
tk.Label(legend, text=f"■ Middel ({WARM}-{HOT} °C)", bg=WHITE, fg=MEDIUM_COLOR,
         font=BOLD).pack(side="left", padx=12)
tk.Label(legend, text=f"■ Høj (fra {HOT} °C)", bg=WHITE, fg=HIGH_COLOR, font=BOLD).pack(side="left")
figure = Figure(figsize=(9.2, 3.8), dpi=100)
figure.subplots_adjust(left=0.07, right=0.98, bottom=0.18, top=0.97)  # room for the labels
axes = figure.add_subplot()
graph = FigureCanvasTkAgg(figure, master=chart_box)
graph.get_tk_widget().pack(fill="x")

# ---------- Start ----------

# Show the newest saved values, so the cards are not empty when the program starts
for name in names:
    rows = run_sql("SELECT value FROM data WHERE device = ? ORDER BY id DESC LIMIT 1", (names[name],))
    if rows:
        saved_value = rows[0][0]
        value_labels[name].config(text=saved_value)
        home_tiles[name].config(text=names[name] + ": " + saved_value)
        if name == TEMP:
            color_temperature(float(saved_value.split()[0]))
refresh_table()
for time, message in run_sql("SELECT time, message FROM events ORDER BY id DESC LIMIT 50"):
    events_list.insert("end", clock(time) + "   " + message)
update_status()
show_home()

if __name__ == "__main__":
    root.protocol("WM_DELETE_WINDOW", close)
    client.connect_async(BROKER_IP, PORT)  # opens the window even if the Pi is off
    client.loop_start()                    # keeps listening in the background
    root.mainloop()
