# Solomons-Borenstein Telegraph System

The browser app connects two clients using a small WebSocket signaling server and a WebRTC data channel. The server forwards only connection setup details; messages are sent directly between the two browsers.

## Run locally

```powershell
python -m pip install -r requirements.txt
python server.py
```

Open `http://localhost:8080` in both browsers. In the first browser, choose **Create room** and share the displayed four-character alphanumeric room code. In the second, enter that code and choose **Join room**.

## ESP-32 button input

The browser listens for button events at `/buttons`. Use the Arduino sketch in `esp32/SBTelegramButtons/SBTelegramButtons.ino` to send GPIO presses to the same server. Set the Wi-Fi credentials and the server's LAN IP address in the sketch, then install the **WebSockets_Generic** library by Khoi Hoang in the Arduino IDE. Start the server on the same network and open its address in the browser. The default pin mapping is GPIO 18 = left, GPIO 19 = right, GPIO 21 = up, and GPIO 22 = down.

Wire each momentary button between its GPIO pin and GND; the sketch enables `INPUT_PULLUP` and debounces presses. Use the ESP-32's 3.3V GPIO pins only. Each open browser tab receives the button events, which use the same three-press character decoder as the arrow keys.

## ESP-32 to ESP-32 messages over the internet

The `ESP32_WorkingButtons/ESP32_WorkingButtons.ino` sketch can send completed messages to another ESP-32 through this server. Deploy the server using the Render instructions below, then install **WebSockets_Generic** by Khoi Hoang in the Arduino IDE. In the sketch, set `WIFI_SSID`, `WIFI_PASSWORD`, and `SERVER_HOST` (hostname only, without `https://`). Set `DEVICE_ROOM` to the same random 32-character hexadecimal key on both devices; in PowerShell, generate one with `[guid]::NewGuid().ToString("N")`. Paste the trusted root CA certificate for your server into `SERVER_CA_CERT` so the sketch can verify its secure WebSocket connection.

Upload the sketch to both devices. Enter a message using the buttons, then press ↑ ↑ ↑ (`UUU`) to send it. The receiving ESP-32 prints it in the Serial Monitor at 115200 baud. Both devices must be online and connected to the same room at the same time; the server relays messages live and does not store them for offline delivery. Keep the room key private and replace the example value before use.

## Deploy online with Render

Render is one option for hosting this as a Python web service. It supports the WebSocket signaling endpoint. The folder must be in a Git repository connected to your Render account.

### 1. Push the project to GitHub

Create an empty GitHub repository, then run these commands in PowerShell:

```powershell
cd C:\Telegraph
git init -b main
git add README.md index.html server.py requirements.txt test_server.py
git commit -m "Add telegraph web app"
git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
git push -u origin main
```

Replace the GitHub URL with your repository's URL. GitHub may ask you to authenticate through your browser.

### 2. Create the Render service

1. Sign in to [Render](https://dashboard.render.com/) and choose **New > Web Service**.
2. Connect GitHub if prompted, then select the repository you just pushed.
3. Configure the service:
   - **Language:** Python 3
   - **Root Directory:** leave blank if the files are at the repository root
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python server.py`
   - **Instance count:** one
4. Choose a plan and click **Create Web Service**. Render sets `PORT` automatically; the server already uses it.
5. When the deploy finishes, open the HTTPS URL Render gives you.

### 3. Connect the two clients

Open the same HTTPS URL in both browsers. In the first, choose **Create room** and share the displayed four-character alphanumeric room code. In the second, enter the code and choose **Join room**.

The room list is kept in server memory, so use one service instance. Free Render services can sleep after 15 minutes without traffic and may take about a minute to wake up. This app uses STUN for direct WebRTC connections; some restrictive networks also require a TURN relay.

See Render's [Web Services guide](https://render.com/docs/web-services) and [free instance limitations](https://render.com/docs/free#free-web-services) for current hosting details.
