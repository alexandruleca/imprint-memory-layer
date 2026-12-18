import { personHeaders } from "./api";
import {
  encodeWav, MicrophoneAccessError, microphoneAccessAllows, microphoneProblem, microphoneSettingsHelp,
  openVoiceMicrophone, VoiceGate, type MicrophoneStep,
} from "./voice-client";
import { readVoicePreferences } from "./voice-preferences";

export type DictationState = {
  phase: "idle" | "loading" | "missing" | "installing" | "listening" | "finishing" | "error";
  detail?: string;
  percent?: number;
  /** The system refused the microphone, and its settings can allow it. */
  settings?: boolean;
};

/** A rolling 20 ms gate. A pause ends a phrase, never the session. At the WAV
 * limit keep a second of context for a word that straddles the boundary. */
export class Phrases {
  private readonly pauseFrames = 18;
  private gate = new VoiceGate(this.pauseFrames);
  private overlap = 0;
  constructor(private emit: (frames: Float32Array[], continued: boolean) => void) {}

  feed(frame: Float32Array) {
    const { complete } = this.gate.feed(frame, false, .016);
    if (!complete) return;
    if (!this.overlap || complete.length > this.overlap + this.pauseFrames) this.emit(complete, this.overlap > 0);
    this.overlap = 0;
    if (complete.length >= VoiceGate.maxFrames) {
      this.gate.frames = complete.slice(-50);
      this.gate.active = true;
      this.overlap = this.gate.frames.length;
    }
  }

  finish() {
    if (this.gate.frames.length > this.overlap) this.emit(this.gate.frames, this.overlap > 0);
    this.gate.reset();
    this.overlap = 0;
  }
}

/** Trim repeated context only across an uninterrupted phrase's forced cut. */
export function continuation(previous: string, text: string) {
  const words = text.split(/\s+/);
  const clean = (word: string) => word.toLowerCase().replace(/[.,!?;:]+$/u, "");
  const tail = previous.split(/\s+/).slice(-12).map(clean);
  for (let n = Math.min(tail.length, words.length); n > 0; n--) {
    if (tail.slice(-n).every((word, i) => word === clean(words[i]))) return words.slice(n).join(" ");
  }
  return text;
}

export class Dictation {
  private socket?: WebSocket;
  private stream?: MediaStream;
  private context?: AudioContext;
  private capture?: AudioWorkletNode;
  private phrases?: Phrases;
  private pending: boolean[] = [];
  private previous = "";
  private finishing = false;

  constructor(private update: (state: DictationState) => void, private insert: (text: string) => void) {}

  start(install: boolean) {
    const secret = personHeaders()["X-Imprint-Dashboard"];
    if (!secret) return this.fail("Open the dashboard from Istaryo to dictate.");
    this.update(install ? { phase: "installing", detail: "Checking model files…" }
      : { phase: "loading", detail: "Preparing dictation…" });
    const url = new URL("/api/voice/dictation", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = this.socket = new WebSocket(url);
    socket.onopen = () => socket.send(JSON.stringify({ action: install ? "install" : "start", secret }));
    socket.onclose = () => this.fail("Dictation disconnected. Start again to continue.");
    socket.onmessage = event => {
      const result = JSON.parse(event.data);
      switch (result.type) {
        case "ready": void this.listen(); break;
        case "progress":
          this.update({ phase: "installing", percent: Math.floor(result.done * 100 / result.total) });
          break;
        case "installed": this.end({ phase: "idle", detail: "Model ready. Start dictation when you’re ready." }); break;
        case "missing": this.end({ phase: "missing" }); break;
        case "text": {
          const continued = this.pending.shift();
          const text = continued ? continuation(this.previous, result.text) : result.text;
          this.previous = result.text;
          if (text) this.insert(text);
          break;
        }
        case "stopped": this.end({ phase: "idle" }); break;
        case "error": this.fail(result.message); break;
      }
    };
  }

  private async listen() {
    const platform = window.electronAPI?.platform;
    let step: MicrophoneStep = "permission";
    try {
      const access = await window.electronAPI?.requestMicrophoneAccess?.();
      if (!this.socket) return;
      if (access && !microphoneAccessAllows(access.status, platform)) throw new MicrophoneAccessError(access.status);
      step = "device";
      const stream = await openVoiceMicrophone(readVoicePreferences().inputDevice);
      if (!this.socket) { stream.getTracks().forEach(track => track.stop()); return; }
      this.stream = stream;
      stream.getAudioTracks().forEach(track => { track.onended = () => this.stop(); });
      step = "worklet";
      const context = this.context = new AudioContext();
      await context.audioWorklet.addModule("/audio/imprint-capture.js");
      if (!this.socket) return;
      step = "graph";
      const capture = this.capture = new AudioWorkletNode(context, "imprint-capture");
      this.phrases = new Phrases((frames, continued) => {
        if (this.socket?.readyState !== WebSocket.OPEN) return;
        if (this.pending.length >= 8) {
          this.fail("Dictation could not keep up. Check the last phrase and try again.");
          return;
        }
        this.pending.push(continued);
        this.socket.send(encodeWav(frames, context.sampleRate));
      });
      capture.port.onmessage = event => this.phrases?.feed(event.data);
      capture.onprocessorerror = () => this.fail("Microphone audio processing stopped.");
      const muted = context.createGain();
      muted.gain.value = 0;
      context.createMediaStreamSource(stream).connect(capture).connect(muted).connect(context.destination);
      await context.resume();
      if (this.socket && !this.finishing) this.update({ phase: "listening" });
    } catch (error) {
      if (this.socket) this.fail(microphoneProblem(step, error, platform), microphoneSettingsHelp(step, error, platform));
    }
  }

  private release() {
    if (this.capture) {
      this.capture.port.onmessage = null;
      this.capture.onprocessorerror = null;
      this.capture.disconnect();
      this.capture = undefined;
    }
    this.stream?.getTracks().forEach(track => { track.onended = null; track.stop(); });
    this.stream = undefined;
    void this.context?.close();
    this.context = undefined;
    this.phrases = undefined;
  }

  stop() {
    if (!this.phrases) return this.end({ phase: "idle" });
    this.finishing = true;
    this.phrases.finish();
    this.release();
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.update({ phase: "finishing", detail: "Finishing dictation…" });
      this.socket.send("stop");
    }
  }

  private fail(detail: string, settings = false) { this.end({ phase: "error", detail, settings }); }

  private end(state: DictationState) {
    this.dispose();
    this.update(state);
  }

  dispose() {
    this.release();
    if (this.socket) {
      this.socket.onopen = this.socket.onmessage = this.socket.onclose = null;
      this.socket.close();
      this.socket = undefined;
    }
    this.pending = [];
    this.previous = "";
  }
}
