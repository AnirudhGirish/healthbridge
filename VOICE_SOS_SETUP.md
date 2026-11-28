# Voice SOS – how it works and how to test it

## What it does
* Patients turn voice SOS on once per device, from **Emergency SOS → Turn voice SOS on** or the microphone chip in
  the top bar. The browser asks for the microphone the first time.
* From then on HealthBridge listens on **every page** while it is open (the choice is remembered in the browser as
  `hb-voice-sos`). The top-bar chip shows **Listening** with a pulsing dot, and the Emergency page shows the state and
  the words it last heard, so it is always clear whether the microphone is on.
* Saying **“help me”**, **“help needed”**, **“need help”**, **“emergency”**, **“call an ambulance”**, **“SOS”**,
  **“bachao”** or **“madad”** (or just “help” on its own) opens a full-screen **10-second countdown**. No button press
  is needed. Saying **“cancel”**, **“stop”**, **“no”** or **“false alarm”**, pressing **Cancel** or pressing **Escape**
  stops it; otherwise the request is sent with the GPS location (requested during the countdown), the typed location
  and message if any, and the emergency details the patient chose to share.
* The big **SOS** button uses the same overlay with a 5-second countdown, so an accidental tap can be undone.
* After a cancel, wake phrases are ignored for 4 seconds so the same words cannot re-trigger it.

## Limits
* Uses the browser's Web Speech API: best in desktop and Android Chrome and in Edge. Safari support is partial,
  Firefox has none (the chip then says “Voice not supported” and the SOS button remains).
* Only works while HealthBridge is open in an active tab – it cannot listen when the browser is closed or the phone is
  locked. Requires HTTPS (or `localhost`).
* In Chrome and Edge, recognition is done by the browser maker's speech service; HealthBridge never records or stores
  audio. This is disclosed in the Privacy Policy.
* It is not a replacement for calling **112**.

## Manual test
1. Sign in as a patient, open **Emergency SOS**, press **Turn voice SOS on** and allow the microphone.
2. Check that the top-bar chip says **Listening** and the Emergency page shows what it hears.
3. Say “help me”. The countdown appears and speaks. Say “cancel” – it closes and nothing is sent.
4. Open another page (e.g. Medicines), say “emergency”, let the countdown finish. You are taken to the request page,
   and the hospital dashboard shows the new request.
5. Turn voice SOS off from the chip and confirm it shows **Voice SOS off**.

The logic (wake phrases, cancel, quiet period, every-page listening, chip state) is also exercised automatically in
Chrome with a simulated speech engine – see `TEST_RESULTS.md`.
