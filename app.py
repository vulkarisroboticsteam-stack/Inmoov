import sys
sys.coinit_flags = 0  # força MTA no Windows antes de qualquer lib gráfica

import os
import time
import asyncio
import base64
import json
import cv2
import cvzone
from cvzone.HandTrackingModule import HandDetector
from bleak import BleakScanner, BleakClient
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn
import warnings
import math
import threading
import re
import unicodedata


warnings.filterwarnings("ignore", category=UserWarning, module="google.protobuf.symbol_database")

try:
    from bleak.backends.winrt.util import uninitialize_sta
    uninitialize_sta()
except Exception:
    pass

DEVICE_NAME = "InMoov_Hand"
RX_CHAR_UUID = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
TX_CHAR_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
DEFAULT_DATA_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else APP_DIR
DATA_DIR = os.environ.get("INMOOV_DATA_DIR", DEFAULT_DATA_DIR)
MOTIONS_DIR = os.path.join(DATA_DIR, "movimentos")
SETTINGS_FILE = os.path.join(DATA_DIR, "inmoov_settings.json")
FRONTEND_DIST_DIR = os.path.join(BUNDLE_DIR, "frontend", "dist")

from pydantic import BaseModel

class CameraSelection(BaseModel):
    index: int


class MotionModeSelection(BaseModel):
    mode: str


class MotionRecordRequest(BaseModel):
    name: str


class MotionSelection(BaseModel):
    motion_id: str


class MotionUpdateRequest(BaseModel):
    name: str


class FingerControlSettings(BaseModel):
    disabled_fingers: list[bool]


class FingerDirectionSettings(BaseModel):
    inverted_fingers: list[bool]


class GestureSettings(BaseModel):
    blocked_gestures: list[str]


class MaintenanceModeRequest(BaseModel):
    active: bool


class MaintenanceFingerRequest(BaseModel):
    finger: int
    raised: bool


def load_inverted_fingers():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as file:
            settings = json.load(file)
        inverted_fingers = settings.get("inverted_fingers") if isinstance(settings, dict) else None
        if (
            isinstance(inverted_fingers, list)
            and len(inverted_fingers) == 5
            and all(isinstance(value, bool) for value in inverted_fingers)
        ):
            return inverted_fingers
    except (OSError, UnicodeError, json.JSONDecodeError):
        pass
    return [False, False, False, False, False]


def save_inverted_fingers(inverted_fingers):
    os.makedirs(DATA_DIR, exist_ok=True)
    settings = {}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as file:
            existing_settings = json.load(file)
        if isinstance(existing_settings, dict):
            settings = existing_settings
    except (OSError, UnicodeError, json.JSONDecodeError):
        pass

    settings["inverted_fingers"] = list(inverted_fingers)
    temporary_path = f"{SETTINGS_FILE}.tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8", newline="\n") as file:
            json.dump(settings, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, SETTINGS_FILE)
    except OSError:
        try:
            os.remove(temporary_path)
        except OSError:
            pass
        raise


# Estado Global
class AppState:
    ble_connected = False
    ble_searching = False
    ble_client = None
    prev_fingers_str = ""
    last_send_time = 0
    send_interval = 0.05
    current_frame = None
    current_fingers = ""
    current_status = "WAITING"
    fps = 0
    fingers_to_send = None
    current_hand_type = ""
    camera_index = 0
    ble_error = None

    def __init__(self):
        self.motion_lock = threading.Lock()
        self.control_mode = "realtime"
        self.disabled_fingers = [False, False, False, False, False]
        self.inverted_fingers = load_inverted_fingers()
        self.blocked_gestures = []
        # The firmware starts with all fingers raised and the wrist centered.
        self.output_fingers = "11111"
        self.output_wrist = 90
        self.motion_mode = "realtime"
        self.is_recording = False
        self.recording_started_at = None
        self.recorded_motion = []
        self.recorded_duration = 0.0
        self.playback_started_at = None
        self.live_command = None
        self.last_recorded_command = None
        self.recording_name = None
        self.recording_motion_id = None
        self.selected_motion_name = None
        self.selected_motion_id = None

state = AppState()
_ble_loop = None
_ble_thread = None
app = FastAPI()


def motion_id_from_name(name):
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    motion_id = re.sub(r"[^a-zA-Z0-9]+", "_", normalized).strip("_").lower()
    return motion_id[:80] or "movimento"


def motion_file_path(motion_id):
    if not re.fullmatch(r"[a-z0-9_]{1,80}", motion_id or ""):
        return None
    return os.path.join(MOTIONS_DIR, f"{motion_id}.txt")


def parse_motion_file(path):
    motion_id = os.path.splitext(os.path.basename(path))[0]
    motion_name = motion_id.replace("_", " ").title()
    duration = 0.0
    samples = []

    try:
        with open(path, "r", encoding="utf-8") as file:
            for raw_line in file:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("name="):
                    motion_name = line[5:].strip() or motion_name
                    continue
                if line.startswith("duration="):
                    try:
                        duration = max(0.0, float(line[9:].strip()))
                    except ValueError:
                        pass
                    continue
                if "|" not in line:
                    continue
                time_text, command = line.split("|", 1)
                if not re.fullmatch(r"\$[01]{5},\d{3}", command):
                    continue
                try:
                    sample_time = max(0.0, float(time_text.strip()))
                except ValueError:
                    continue
                samples.append({"time": sample_time, "command": command})
    except (OSError, UnicodeError):
        return None

    if not samples:
        return None

    samples.sort(key=lambda sample: sample["time"])
    duration = max(duration, samples[-1]["time"])
    return {
        "id": motion_id,
        "name": motion_name,
        "duration": duration,
        "count": len(samples),
        "samples": samples,
    }


def list_saved_motions():
    os.makedirs(MOTIONS_DIR, exist_ok=True)
    motions = []
    for filename in os.listdir(MOTIONS_DIR):
        if not filename.lower().endswith(".txt"):
            continue
        motion = parse_motion_file(os.path.join(MOTIONS_DIR, filename))
        if motion:
            motions.append({
                "id": motion["id"],
                "name": motion["name"],
                "duration": round(motion["duration"], 2),
                "count": motion["count"],
            })
    return sorted(motions, key=lambda motion: motion["name"].casefold())


def write_motion_file(path, name, samples, duration):
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write("# InMoov Hub motion recording\n")
        file.write(f"name={name}\n")
        file.write(f"duration={duration:.3f}\n")
        file.write("# seconds|command\n")
        for sample in samples:
            file.write(f"{sample['time']:.3f}|{sample['command']}\n")

    return path


def save_motion_file(name, motion_id, samples, duration):
    os.makedirs(MOTIONS_DIR, exist_ok=True)
    path = motion_file_path(motion_id)
    if path is None:
        raise ValueError("Nome de movimento inválido.")
    if os.path.exists(path):
        raise FileExistsError(path)
    return write_motion_file(path, name, samples, duration)


def load_saved_motion(motion_id):
    path = motion_file_path(motion_id)
    if path is None or not os.path.isfile(path):
        return None
    return parse_motion_file(path)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def notificacao_ble(sender, data):
    try:
        print("Recebido da ESP32:", data.decode("utf-8").strip())
    except Exception:
        pass

def ble_disconnect_callback(client):
    print("ESP32 desconectada!")
    state.ble_connected = False
    state.ble_client = None
    state.ble_error = None

async def connect_ble():
    if state.ble_searching:
        return
    state.ble_searching = True
    state.ble_error = None
    print("Procurando ESP32 via Bluetooth BLE...")
    try:
        if state.ble_client and state.ble_connected:
            try:
                await state.ble_client.disconnect()
            except:
                pass
        state.ble_client = None
        state.ble_connected = False
        
        devices = await BleakScanner.discover(timeout=8)
        target_device = None
        for device in devices:
            if device.name and DEVICE_NAME in device.name:
                target_device = device
                break
                
        if target_device:
            print(f"ESP32 encontrada: {target_device.name}")
            state.ble_client = BleakClient(target_device, disconnected_callback=ble_disconnect_callback)
            await state.ble_client.connect()
            state.ble_connected = True
            state.ble_error = None
            print("Conectado à ESP32 via BLE.")
            try:
                await state.ble_client.start_notify(TX_CHAR_UUID, notificacao_ble)
            except:
                pass
        else:
            print("ESP32 não encontrada.")
            state.ble_error = "ESP32 não encontrada."
    except Exception as e:
        err_msg = str(e)
        print(f"Erro BLE: {err_msg}")
        state.ble_error = err_msg
    finally:
        state.ble_searching = False

async def ble_sender_loop():
    prev_sent = ""
    last_send_time = 0
    send_interval = 0.05
    
    while True:
        update_playback_command()
        if state.ble_connected and state.ble_client and state.fingers_to_send:
            to_send = state.fingers_to_send
            if to_send != prev_sent and (time.time() - last_send_time) > send_interval:
                try:
                    await state.ble_client.write_gatt_char(RX_CHAR_UUID, to_send.encode("utf-8"), response=False)
                    prev_sent = to_send
                    last_send_time = time.time()
                except Exception as e:
                    pass
        await asyncio.sleep(0.01)


def ble_event_loop_worker():
    global _ble_loop
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _ble_loop = loop
    loop.create_task(ble_sender_loop())
    try:
        loop.run_forever()
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.close()
        _ble_loop = None


def start_ble_worker():
    global _ble_thread
    if _ble_thread and _ble_thread.is_alive():
        return
    _ble_thread = threading.Thread(
        target=ble_event_loop_worker,
        name="InMoov-BLE",
        daemon=True,
    )
    _ble_thread.start()


def submit_ble(coroutine):
    if sys.platform == "win32":
        if _ble_loop is None or not _ble_loop.is_running():
            coroutine.close()
            raise RuntimeError("O loop BLE ainda não está disponível.")
        return asyncio.run_coroutine_threadsafe(coroutine, _ble_loop)
    return asyncio.create_task(coroutine)


async def await_ble(coroutine):
    task = submit_ble(coroutine)
    if isinstance(task, asyncio.Task):
        return await task
    return await asyncio.wrap_future(task)


async def disconnect_ble():
    if state.ble_client and state.ble_connected:
        try:
            await state.ble_client.disconnect()
        except Exception as exc:
            print(f"Erro ao desconectar BLE: {exc}")
    state.ble_client = None
    state.ble_connected = False
    state.ble_searching = False
    state.ble_error = None


async def write_ble_command(command):
    if not state.ble_connected or not state.ble_client:
        return False
    await state.ble_client.write_gatt_char(
        RX_CHAR_UUID,
        command.encode("utf-8"),
        response=False,
    )
    return True


def update_live_command(command):
    """Atualiza o comando da câmera e registra somente mudanças de pose."""
    now = time.monotonic()
    with state.motion_lock:
        if state.control_mode == "maintenance":
            return

        state.live_command = command
        effective_command = apply_disabled_fingers_locked(command)
        if state.is_recording and state.recording_started_at is not None:
            elapsed = max(0.0, now - state.recording_started_at)
            state.recorded_duration = elapsed
            if effective_command != state.last_recorded_command:
                state.recorded_motion.append({"time": elapsed, "command": effective_command})
                state.last_recorded_command = effective_command

        if state.motion_mode == "realtime":
            set_output_command_locked(effective_command)


def apply_disabled_fingers_locked(command):
    """Mantém a última posição dos dedos desativados no controle automático."""
    finger_bits, wrist_text = command.split(",", 1)
    desired = list(finger_bits[1:])
    for index, disabled in enumerate(state.disabled_fingers):
        if disabled:
            desired[index] = state.output_fingers[index]
    return f"${''.join(desired)},{wrist_text}"


def set_output_command_locked(command):
    """Mapeia a pose lógica para os bits enviados aos motores."""
    finger_bits, wrist_text = command.split(",", 1)
    state.output_fingers = finger_bits[1:]
    motor_bits = [
        str(1 - int(bit)) if state.inverted_fingers[index] else bit
        for index, bit in enumerate(state.output_fingers)
    ]
    state.fingers_to_send = f"${''.join(motor_bits)},{wrist_text}"
    try:
        state.output_wrist = int(wrist_text)
    except ValueError:
        state.output_wrist = 90


def get_control_status():
    with state.motion_lock:
        return {
            "control_mode": state.control_mode,
            "disabled_fingers": list(state.disabled_fingers),
            "inverted_fingers": list(state.inverted_fingers),
            "output_fingers": state.output_fingers,
            "blocked_gestures": list(state.blocked_gestures),
            "tx_command": state.fingers_to_send or "",
        }


def update_playback_command():
    """Seleciona a pose correspondente ao instante atual do loop gravado."""
    now = time.monotonic()
    with state.motion_lock:
        if (
            state.control_mode == "maintenance"
            or state.motion_mode != "recorded"
            or not state.recorded_motion
        ):
            return

        if state.playback_started_at is None:
            state.playback_started_at = now

        duration = state.recorded_duration
        if duration <= 0:
            selected_command = state.recorded_motion[0]["command"]
            set_output_command_locked(apply_disabled_fingers_locked(selected_command))
            return

        elapsed = (now - state.playback_started_at) % duration
        selected_command = state.recorded_motion[0]["command"]
        for sample in state.recorded_motion:
            if sample["time"] > elapsed:
                break
            selected_command = sample["command"]
        set_output_command_locked(apply_disabled_fingers_locked(selected_command))


def get_motion_status():
    with state.motion_lock:
        return {
            "mode": state.motion_mode,
            "recording": state.is_recording,
            "recording_name": state.recording_name,
            "has_recording": bool(state.recorded_motion),
            "recorded_count": len(state.recorded_motion),
            "recorded_duration": round(state.recorded_duration, 2),
            "selected_motion_id": state.selected_motion_id,
            "selected_motion_name": state.selected_motion_name,
        }


def start_recording(name, motion_id):
    now = time.monotonic()
    with state.motion_lock:
        state.motion_mode = "realtime"
        state.playback_started_at = None
        state.recorded_motion = []
        state.recorded_duration = 0.0
        state.recording_started_at = now
        state.is_recording = True
        state.last_recorded_command = None
        state.recording_name = name
        state.recording_motion_id = motion_id
        state.selected_motion_id = None
        state.selected_motion_name = None

        initial_command = f"${state.output_fingers},{state.output_wrist:03d}"
        state.recorded_motion.append({"time": 0.0, "command": initial_command})
        state.last_recorded_command = initial_command


def stop_recording():
    now = time.monotonic()
    with state.motion_lock:
        was_recording = state.is_recording
        if state.is_recording and state.recording_started_at is not None:
            state.recorded_duration = max(
                state.recorded_duration,
                now - state.recording_started_at,
            )
        state.is_recording = False
        state.recording_started_at = None
        return {
            "count": len(state.recorded_motion) if was_recording else 0,
            "duration": state.recorded_duration,
            "name": state.recording_name,
            "motion_id": state.recording_motion_id,
            "samples": list(state.recorded_motion),
        }

def camera_thread_func():
    current_index = state.camera_index
    cap = cv2.VideoCapture(current_index)
    if not cap.isOpened():
        print(f"Erro: Não foi possível acessar a câmera {current_index}.")

    detector = HandDetector(maxHands=1, detectionCon=0.7)
    pTime = 0
    
    while True:
        if state.camera_index != current_index:
            if cap and cap.isOpened():
                cap.release()
            current_index = state.camera_index
            cap = cv2.VideoCapture(current_index)
            if not cap.isOpened():
                print(f"Erro: Não foi possível acessar a câmera {current_index}.")
                time.sleep(1)
                continue

        if cap is None or not cap.isOpened():
            time.sleep(1)
            continue

        success, img = cap.read()
        if not success:
            time.sleep(0.01)
            continue
            
        hands, img = detector.findHands(img, draw=False)
        fingers_str = ""
        status_msg = "NO HAND"
        
        if hands:
            hand = hands[0]
            if 'lmList' in hand:
                lmList = hand['lmList']
                connections = [(0, 1), (1, 2), (2, 3), (3, 4), 
                               (0, 5), (5, 6), (6, 7), (7, 8), 
                               (5, 9), (9, 10), (10, 11), (11, 12), 
                               (9, 13), (13, 14), (14, 15), (15, 16), 
                               (13, 17), (17, 18), (18, 19), (19, 20), 
                               (0, 17), (5, 9), (9, 13), (13, 17)]
                for start, end in connections:
                    x1, y1 = lmList[start][0], lmList[start][1]
                    x2, y2 = lmList[end][0], lmList[end][1]
                    cv2.line(img, (x1, y1), (x2, y2), (255, 136, 0), 2)
                for lm in lmList:
                    x, y = lm[0], lm[1]
                    cv2.circle(img, (x, y), 5, (255, 136, 0), cv2.FILLED)
                    
            # Custom fingersUp for both palm and back of hands
            fingers = []
            wrist_angle = 90
            if 'lmList' in hand:
                # Thumb
                if lmList[5][0] > lmList[17][0]:
                    fingers.append(1 if lmList[4][0] > lmList[3][0] else 0)
                else:
                    fingers.append(1 if lmList[4][0] < lmList[3][0] else 0)
                
                # 4 Fingers
                for tipId in [8, 12, 16, 20]:
                    fingers.append(1 if lmList[tipId][1] < lmList[tipId - 2][1] else 0)
                
                # Wrist angle calculation (Palm as 90º initial state, rotation to Dorso is 90º-0º for Right Hand and 90º-180º for Left Hand)
                try:
                    # Calculate hand scale (distance from wrist 0 to middle finger base 9)
                    scale = math.hypot(lmList[9][0] - lmList[0][0], lmList[9][1] - lmList[0][1])
                    if scale < 1.0:
                        scale = 1.0
                    
                    # Calculate ratio of horizontal distance between index base (5) and pinky base (17)
                    ratio = (lmList[5][0] - lmList[17][0]) / scale
                    clamped_ratio = max(-0.6, min(0.6, ratio))
                    
                    hand_type = hand.get("type", "Right")
                    if hand_type == "Left":
                        # Left Hand: Palm (clamped_ratio = -0.6) is 90º, Dorso (clamped_ratio = 0.6) is 180º
                        mapped_angle = 90.0 + (clamped_ratio + 0.6) * 75.0
                    else:
                        # Right Hand: Palm (clamped_ratio = 0.6) is 90º, Dorso (clamped_ratio = -0.6) is 0º
                        mapped_angle = 90.0 + (clamped_ratio - 0.6) * 75.0
                    
                    # Round to nearest 5 degrees to reduce jitter and BLE transmission frequency
                    quantized_angle = int(round(mapped_angle / 5.0) * 5.0)
                    wrist_angle = max(0, min(180, quantized_angle))
                except Exception:
                    wrist_angle = 90
            else:
                fingers = [0, 0, 0, 0, 0]
                
            fingers_str = "$" + "".join(map(str, fingers))
            payload_str = f"{fingers_str},{wrist_angle:03d}"
            
            with state.motion_lock:
                control_mode = state.control_mode
                motion_mode = state.motion_mode
                gesture_is_blocked = fingers_str in state.blocked_gestures

            if control_mode == "maintenance":
                status_msg = "MAINTENANCE"
            elif motion_mode == "realtime" and gesture_is_blocked:
                status_msg = "BLOCKED"
            else:
                status_msg = "OK"
                update_live_command(payload_str)
        else:
            hand = None
            fingers_str = ""
            payload_str = ""
                
        cTime = time.time()
        state.fps = int(1 / (cTime - pTime)) if pTime != 0 else 0
        pTime = cTime
        
        state.current_fingers = payload_str

        state.current_status = status_msg
        state.current_hand_type = hand["type"] if hands else ""
        
        _, buffer = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 60])
        state.current_frame = base64.b64encode(buffer).decode('utf-8')
        
        time.sleep(0.01)

@app.on_event("startup")
async def startup_event():
    if sys.platform == "win32":
        try:
            start_ble_worker()
            for _ in range(100):
                if _ble_loop is not None and _ble_loop.is_running():
                    break
                await asyncio.sleep(0.01)
            if _ble_loop is None or not _ble_loop.is_running():
                raise RuntimeError("O loop BLE do Windows não iniciou.")
            submit_ble(connect_ble())
        except Exception as exc:
            state.ble_error = str(exc)
            print(f"Erro ao iniciar worker BLE: {exc}")
    else:
        asyncio.create_task(connect_ble())
        asyncio.create_task(ble_sender_loop())
    threading.Thread(target=camera_thread_func, daemon=True).start()


@app.on_event("shutdown")
async def shutdown_event():
    if _ble_loop is not None and _ble_loop.is_running():
        try:
            await await_ble(disconnect_ble())
        except Exception as exc:
            print(f"Erro ao encerrar worker BLE: {exc}")
        _ble_loop.call_soon_threadsafe(_ble_loop.stop)
        if _ble_thread is not None:
            _ble_thread.join(timeout=2)

@app.post("/api/reconnect_ble")
async def api_reconnect_ble():
    try:
        submit_ble(connect_ble())
    except Exception as exc:
        state.ble_error = str(exc)
        return {"status": "error", "message": state.ble_error}
    return {"status": "reconnecting"}

@app.post("/api/disconnect_ble")
async def api_disconnect_ble():
    try:
        await await_ble(disconnect_ble())
    except Exception as exc:
        state.ble_error = str(exc)
        return {"status": "error", "message": state.ble_error}
    return {"status": "disconnected"}

@app.post("/api/reset_position")
async def api_reset_position():
    with state.motion_lock:
        state.motion_mode = "realtime"
        state.is_recording = False
        state.recording_started_at = None
        state.playback_started_at = None
        state.live_command = "$00000,090"
        set_output_command_locked("$00000,090")
        reset_command = state.fingers_to_send
    if state.ble_connected and state.ble_client:
        try:
            await await_ble(write_ble_command(reset_command))
            return {"status": "ok", "message": "Reset command sent"}
        except Exception as e:
            return {"status": "error", "message": str(e)}
    return {"status": "ok", "message": "State updated, but BLE not connected"}


@app.put("/api/finger-controls")
async def api_set_finger_controls(settings: FingerControlSettings):
    if len(settings.disabled_fingers) != 5:
        raise HTTPException(status_code=400, detail="Informe o estado dos cinco dedos.")

    with state.motion_lock:
        state.disabled_fingers = list(settings.disabled_fingers)
    return {"status": "ok", **get_control_status()}


@app.put("/api/finger-directions")
async def api_set_finger_directions(settings: FingerDirectionSettings):
    if len(settings.inverted_fingers) != 5:
        raise HTTPException(status_code=400, detail="Informe a direção dos cinco motores.")

    with state.motion_lock:
        previous_directions = list(state.inverted_fingers)
        current_pose = f"${state.output_fingers},{state.output_wrist:03d}"
        state.inverted_fingers = list(settings.inverted_fingers)
        set_output_command_locked(current_pose)
        try:
            save_inverted_fingers(state.inverted_fingers)
        except OSError as error:
            state.inverted_fingers = previous_directions
            set_output_command_locked(current_pose)
            raise HTTPException(status_code=500, detail=f"Não foi possível salvar a calibração dos motores: {error}")

    return {"status": "ok", **get_control_status()}


@app.put("/api/gestures")
async def api_set_blocked_gestures(settings: GestureSettings):
    unique_gestures = list(dict.fromkeys(settings.blocked_gestures))
    if any(not re.fullmatch(r"\$[01]{5}", gesture) for gesture in unique_gestures):
        raise HTTPException(status_code=400, detail="Cada gesto deve conter cinco bits válidos.")

    with state.motion_lock:
        state.blocked_gestures = unique_gestures
    return {"status": "ok", **get_control_status()}


@app.post("/api/maintenance/mode")
async def api_set_maintenance_mode(request: MaintenanceModeRequest):
    with state.motion_lock:
        if request.active:
            if state.is_recording:
                raise HTTPException(status_code=409, detail="Pare a gravação antes de entrar no modo de manutenção.")
            state.control_mode = "maintenance"
            state.motion_mode = "realtime"
            state.playback_started_at = None
            command = f"${state.output_fingers},{state.output_wrist:03d}"
            set_output_command_locked(command)
        else:
            state.control_mode = "realtime"
            if state.live_command:
                command = apply_disabled_fingers_locked(state.live_command)
                set_output_command_locked(command)
            else:
                command = f"${state.output_fingers},{state.output_wrist:03d}"
                set_output_command_locked(command)

    return {"status": "ok", **get_control_status()}


@app.post("/api/maintenance/finger")
async def api_set_maintenance_finger(request: MaintenanceFingerRequest):
    if request.finger < 0 or request.finger >= 5:
        raise HTTPException(status_code=400, detail="Dedo inválido.")

    with state.motion_lock:
        if state.control_mode != "maintenance":
            raise HTTPException(status_code=409, detail="Ative o modo de manutenção para mover os dedos manualmente.")

        fingers = list(state.output_fingers)
        fingers[request.finger] = "1" if request.raised else "0"
        command = f"${''.join(fingers)},{state.output_wrist:03d}"
        set_output_command_locked(command)

    return {"status": "ok", **get_control_status()}


@app.get("/api/motions")
async def api_list_motions():
    return {"motions": list_saved_motions()}


@app.get("/api/motion/status")
async def api_motion_status():
    return get_motion_status()


@app.post("/api/motion/record/start")
async def api_start_motion_recording(request: MotionRecordRequest):
    name = request.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Informe um nome para o movimento.")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="O nome deve ter no máximo 80 caracteres.")

    with state.motion_lock:
        if state.control_mode == "maintenance":
            raise HTTPException(status_code=409, detail="Saia do modo de manutenção antes de gravar um movimento.")

    motion_id = motion_id_from_name(name)
    if motion_file_path(motion_id) and os.path.exists(motion_file_path(motion_id)):
        raise HTTPException(status_code=409, detail="Já existe um movimento com esse nome.")

    start_recording(name, motion_id)
    return {"status": "recording", **get_motion_status()}


@app.post("/api/motion/record/stop")
async def api_stop_motion_recording():
    recording = stop_recording()
    if not recording["count"]:
        with state.motion_lock:
            state.recording_name = None
            state.recording_motion_id = None
        return {"status": "empty", **get_motion_status()}

    try:
        save_motion_file(
            recording["name"],
            recording["motion_id"],
            recording["samples"],
            recording["duration"],
        )
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Já existe um movimento com esse nome.")
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail=f"Não foi possível salvar o movimento: {error}")

    with state.motion_lock:
        state.selected_motion_id = recording["motion_id"]
        state.selected_motion_name = recording["name"]
        state.recording_name = None
        state.recording_motion_id = None

    return {
        "status": "recorded",
        "recorded_count": recording["count"],
        "recorded_duration": round(recording["duration"], 2),
        **get_motion_status(),
    }


@app.post("/api/motion/select")
async def api_select_motion(selection: MotionSelection):
    with state.motion_lock:
        if state.control_mode == "maintenance":
            raise HTTPException(status_code=409, detail="Saia do modo de manutenção antes de selecionar um movimento.")

    motion = load_saved_motion(selection.motion_id)
    if motion is None:
        raise HTTPException(status_code=404, detail="Movimento não encontrado.")

    with state.motion_lock:
        if state.is_recording:
            raise HTTPException(status_code=409, detail="Pare a gravação antes de selecionar outro movimento.")
        state.recorded_motion = motion["samples"]
        state.recorded_duration = motion["duration"]
        state.selected_motion_id = motion["id"]
        state.selected_motion_name = motion["name"]
        if state.motion_mode == "recorded":
            state.playback_started_at = time.monotonic()
            command = state.recorded_motion[0]["command"]
            set_output_command_locked(apply_disabled_fingers_locked(command))

    return {"status": "selected", **get_motion_status()}


@app.put("/api/motion/{motion_id}")
async def api_update_motion(motion_id: str, request: MotionUpdateRequest):
    name = request.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Informe um nome para o movimento.")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="O nome deve ter no máximo 80 caracteres.")

    with state.motion_lock:
        if state.is_recording:
            raise HTTPException(status_code=409, detail="Pare a gravação antes de editar um movimento.")

    motion = load_saved_motion(motion_id)
    if motion is None:
        raise HTTPException(status_code=404, detail="Movimento não encontrado.")

    new_motion_id = motion_id_from_name(name)
    old_path = motion_file_path(motion_id)
    new_path = motion_file_path(new_motion_id)
    if old_path is None or new_path is None:
        raise HTTPException(status_code=400, detail="Identificador de movimento inválido.")
    if new_motion_id != motion_id and os.path.exists(new_path):
        raise HTTPException(status_code=409, detail="Já existe um movimento com esse nome.")

    try:
        write_motion_file(new_path, name, motion["samples"], motion["duration"])
        if new_motion_id != motion_id:
            os.remove(old_path)
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"Não foi possível atualizar o movimento: {error}")

    with state.motion_lock:
        if state.selected_motion_id == motion_id:
            state.selected_motion_id = new_motion_id
            state.selected_motion_name = name

    return {"status": "updated", **get_motion_status()}


@app.delete("/api/motion/{motion_id}")
async def api_delete_motion(motion_id: str):
    path = motion_file_path(motion_id)
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Movimento não encontrado.")

    with state.motion_lock:
        if state.is_recording:
            raise HTTPException(status_code=409, detail="Pare a gravação antes de excluir um movimento.")

    try:
        os.remove(path)
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"Não foi possível excluir o movimento: {error}")

    with state.motion_lock:
        if state.selected_motion_id == motion_id:
            state.recorded_motion = []
            state.recorded_duration = 0.0
            state.selected_motion_id = None
            state.selected_motion_name = None
            if state.motion_mode == "recorded":
                state.motion_mode = "realtime"
                state.playback_started_at = None
                if state.live_command:
                    set_output_command_locked(apply_disabled_fingers_locked(state.live_command))

    return {"status": "deleted", **get_motion_status()}


@app.post("/api/motion/mode")
async def api_set_motion_mode(selection: MotionModeSelection):
    if selection.mode not in {"realtime", "recorded"}:
        raise HTTPException(status_code=400, detail="Modo deve ser 'realtime' ou 'recorded'.")

    with state.motion_lock:
        if state.control_mode == "maintenance":
            raise HTTPException(status_code=409, detail="Saia do modo de manutenção para controlar movimentos gravados.")

        if selection.mode == "recorded" and not state.recorded_motion:
            raise HTTPException(status_code=400, detail="Nenhum movimento gravado disponível.")

        state.motion_mode = selection.mode
        if selection.mode == "recorded":
            state.is_recording = False
            state.recording_started_at = None
            state.playback_started_at = time.monotonic()
            command = state.recorded_motion[0]["command"]
            set_output_command_locked(apply_disabled_fingers_locked(command))
        else:
            state.playback_started_at = None
            if state.live_command:
                set_output_command_locked(apply_disabled_fingers_locked(state.live_command))

    return {"status": "ok", **get_motion_status()}


@app.post("/api/motion/playback/start")
async def api_start_motion_playback():
    with state.motion_lock:
        has_recording = bool(state.recorded_motion)
    if not has_recording:
        raise HTTPException(status_code=400, detail="Nenhum movimento gravado disponível.")

    return await api_set_motion_mode(MotionModeSelection(mode="recorded"))


@app.post("/api/motion/playback/stop")
async def api_stop_motion_playback():
    return await api_set_motion_mode(MotionModeSelection(mode="realtime"))


@app.get("/api/cameras")
async def get_cameras():
    import subprocess
    try:
        output = subprocess.check_output('wmic path Win32_PnPEntity where "PNPClass=\'Image\' OR PNPClass=\'Camera\'" get Caption /value', shell=True).decode('utf-8', errors='ignore')
        cameras = []
        for line in output.split('\n'):
            line = line.strip()
            if line.startswith('Caption='):
                name = line.split('=', 1)[1]
                if name:
                    cameras.append(name)
        if not cameras:
            return {"cameras": ["Câmera 0", "Câmera 1", "Câmera 2"]}
        return {"cameras": cameras}
    except Exception as e:
        return {"cameras": ["Câmera 0", "Câmera 1", "Câmera 2"]}

@app.post("/api/set_camera")
async def api_set_camera(cam: CameraSelection):
    state.camera_index = cam.index
    return {"status": "ok", "camera_index": state.camera_index}

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            if state.current_frame:
                motion = get_motion_status()
                controls = get_control_status()
                payload = {
                    "frame": state.current_frame,
                    "fps": state.fps,
                    "ble_connected": state.ble_connected,
                    "ble_searching": state.ble_searching,
                    "fingers_str": state.current_fingers,
                    "status": state.current_status,
                    "hand_type": state.current_hand_type,
                    "ble_error": state.ble_error,
                    "tx_command": state.fingers_to_send or "",
                    "motion_mode": motion["mode"],
                    "recording": motion["recording"],
                    "recording_name": motion["recording_name"],
                    "has_recording": motion["has_recording"],
                    "recorded_count": motion["recorded_count"],
                    "recorded_duration": motion["recorded_duration"],
                    "selected_motion_id": motion["selected_motion_id"],
                    "selected_motion_name": motion["selected_motion_name"],
                    "control_mode": controls["control_mode"],
                    "disabled_fingers": controls["disabled_fingers"],
                    "inverted_fingers": controls["inverted_fingers"],
                    "output_fingers": controls["output_fingers"],
                    "blocked_gestures": controls["blocked_gestures"]
                }
                await websocket.send_text(json.dumps(payload))
            await asyncio.sleep(0.03) # ~30 FPS limit for WS transmission
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"Erro no WebSocket: {e}")


@app.get("/health")
async def health_check():
    return {"status": "ok"}


if os.path.isdir(FRONTEND_DIST_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST_DIR, html=True), name="frontend")


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("INMOOV_HOST", "127.0.0.1"),
        port=int(os.environ.get("INMOOV_PORT", "8000")),
    )
