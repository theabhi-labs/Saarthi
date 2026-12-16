export const TARGET_AUDIO_SAMPLE_RATE = 16_000;
export const MAX_CAPTURE_DURATION_MS = 45_000;
export const MIN_CAPTURE_DURATION_MS = 100;
export const MAX_WAV_PAYLOAD_BYTES = 2_097_152; // 2 MiB

/**
 * Downsamples arbitrary hardware sample rate (e.g. 44.1 / 48 kHz) mono float PCM
 * cleanly to 16 kHz mono float PCM using linear interpolation.
 */
export function downsampleTo16kHzMono(input: Float32Array, sourceSampleRate: number): Float32Array {
  if (input.length === 0) {
    return new Float32Array(0);
  }
  if (sourceSampleRate === TARGET_AUDIO_SAMPLE_RATE) {
    return new Float32Array(input);
  }
  if (sourceSampleRate < TARGET_AUDIO_SAMPLE_RATE) {
    const ratio = sourceSampleRate / TARGET_AUDIO_SAMPLE_RATE;
    const outputLength = Math.max(1, Math.round(input.length / ratio));
    const output = new Float32Array(outputLength);
    for (let i = 0; i < outputLength; i += 1) {
      const srcIdx = Math.min(input.length - 1, Math.floor(i * ratio));
      output[i] = input[srcIdx] ?? 0;
    }
    return output;
  }

  const ratio = sourceSampleRate / TARGET_AUDIO_SAMPLE_RATE;
  const outputLength = Math.max(1, Math.floor(input.length / ratio));
  const output = new Float32Array(outputLength);
  for (let i = 0; i < outputLength; i += 1) {
    const exactIndex = i * ratio;
    const left = Math.floor(exactIndex);
    const right = Math.min(input.length - 1, left + 1);
    const frac = exactIndex - left;
    const s0 = input[left] ?? 0;
    const s1 = input[right] ?? 0;
    output[i] = s0 + (s1 - s0) * frac;
  }
  return output;
}

/**
 * Encodes normalized [-1, 1] mono 16 kHz float samples into a canonical 44-byte RIFF/WAVE 16-bit PCM buffer.
 */
export function encodeWav16BitPcm(
  pcmSamples: Float32Array,
  sampleRate = TARGET_AUDIO_SAMPLE_RATE
): Uint8Array {
  const numSamples = pcmSamples.length;
  const dataBytes = numSamples * 2;
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);

  const writeAscii = (offset: number, str: string): void => {
    for (let i = 0; i < str.length; i += 1) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeAscii(0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeAscii(8, 'WAVE');
  writeAscii(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM fmt subchunk size
  view.setUint16(20, 1, true); // PCM format tag = 1
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(36, 'data');
  view.setUint32(40, dataBytes, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const sample = Math.max(-1, Math.min(1, pcmSamples[i] ?? 0));
    const intSample = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    view.setInt16(offset, Math.round(intSample), true);
    offset += 2;
  }

  return new Uint8Array(buffer);
}

export function uint8ArrayToBase64(bytes: Uint8Array): string {
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    const slice = bytes.subarray(i, i + chunk);
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

export const WORKLET_PROCESSOR_URL = './worklets/saarthi-pcm-processor.js';

export interface CapturedVoiceAudio {
  wavBytes: Uint8Array;
  audioBase64: string;
  durationMs: number;
}

export interface PttRecorderOptions {
  onLevel?: (level: number) => void;
  onAutoStop?: () => void;
  maxDurationMs?: number;
  getUserMedia?: (constraints: MediaStreamConstraints) => Promise<MediaStream>;
  createAudioContext?: () => AudioContext;
}

export function mapMediaErrorToSafeMessage(err: unknown): {
  code: 'permission_denied' | 'device_unavailable' | 'capture_error';
  message: string;
} {
  if (err && typeof err === 'object' && 'name' in err) {
    const name = typeof err.name === 'string' ? err.name : '';
    if (
      name === 'NotAllowedError' ||
      name === 'PermissionDeniedError' ||
      name === 'SecurityError'
    ) {
      return {
        code: 'permission_denied',
        message:
          'Microphone permission was denied. Enable Voice Input and allow microphone access.',
      };
    }
    if (
      name === 'NotFoundError' ||
      name === 'DevicesNotFoundError' ||
      name === 'NotReadableError'
    ) {
      return {
        code: 'device_unavailable',
        message: 'No active microphone device was found or the device is currently busy.',
      };
    }
  }
  return {
    code: 'capture_error',
    message: err instanceof Error ? err.message : 'Unable to initialize microphone capture.',
  };
}

/**
 * Push-to-Talk in-memory microphone capture recorder.
 * Never persists files to disk; always releases MediaStreamTracks & AudioContext.
 */
export class PttAudioRecorder {
  private readonly onLevel: ((level: number) => void) | undefined;
  private readonly onAutoStop: (() => void) | undefined;
  private readonly maxDurationMs: number;
  private readonly requestStream: (c: MediaStreamConstraints) => Promise<MediaStream>;
  private readonly makeAudioContext: () => AudioContext;

  private stream: MediaStream | null = null;
  private audioContext: AudioContext | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private autoStopTimer: ReturnType<typeof setTimeout> | null = null;

  private chunks: Float32Array[] = [];
  private totalSamples = 0;
  private startedAtMs = 0;
  private sourceSampleRate = 48_000;
  private active = false;

  public constructor(options: PttRecorderOptions = {}) {
    this.onLevel = options.onLevel;
    this.onAutoStop = options.onAutoStop;
    this.maxDurationMs = Math.min(
      options.maxDurationMs ?? MAX_CAPTURE_DURATION_MS,
      MAX_CAPTURE_DURATION_MS
    );
    this.requestStream =
      options.getUserMedia ??
      ((constraints) => {
        const mediaDevices =
          typeof navigator !== 'undefined'
            ? (navigator as unknown as { mediaDevices?: MediaDevices }).mediaDevices
            : undefined;
        if (!mediaDevices || typeof mediaDevices.getUserMedia !== 'function') {
          return Promise.reject(
            new DOMException('Media devices API unavailable.', 'NotFoundError')
          );
        }
        return mediaDevices.getUserMedia(constraints);
      });
    this.makeAudioContext = options.createAudioContext ?? (() => new AudioContext());
  }

  public isRecording(): boolean {
    return this.active;
  }

  public async start(): Promise<void> {
    if (this.active) {
      throw new Error('Microphone recording is already active.');
    }

    let acquiredStream: MediaStream;
    try {
      acquiredStream = await this.requestStream({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
    } catch (err) {
      const mapped = mapMediaErrorToSafeMessage(err);
      const out = new Error(mapped.message);
      out.name = mapped.code;
      throw out;
    }

    this.stream = acquiredStream;
    this.chunks = [];
    this.totalSamples = 0;

    try {
      const ctx = this.makeAudioContext();
      this.audioContext = ctx;
      this.sourceSampleRate = ctx.sampleRate || 48_000;

      if (ctx.state === 'suspended') {
        await ctx.resume();
      }

      const source = ctx.createMediaStreamSource(acquiredStream);
      this.sourceNode = source;

      const maxSourceSamples = Math.ceil((this.sourceSampleRate * this.maxDurationMs) / 1000);
      const pushSamples = (samples: Float32Array): void => {
        if (!this.active || samples.length === 0) {
          return;
        }
        let sumSq = 0;
        for (let i = 0; i < samples.length; i += 1) {
          const v = samples[i] ?? 0;
          sumSq += v * v;
        }
        const rms = Math.min(1, Math.sqrt(sumSq / samples.length) * 4);
        this.onLevel?.(rms);

        const remaining = maxSourceSamples - this.totalSamples;
        if (remaining <= 0) {
          this.onAutoStop?.();
          return;
        }
        const accepted = samples.length > remaining ? samples.subarray(0, remaining) : samples;
        this.chunks.push(new Float32Array(accepted));
        this.totalSamples += accepted.length;
        if (this.totalSamples >= maxSourceSamples) {
          this.onAutoStop?.();
        }
      };

      if (typeof ctx.audioWorklet === 'undefined') {
        throw new Error('Web Audio AudioWorklet is required for Push-to-Talk capture.');
      }

      const workletHref =
        typeof window !== 'undefined'
          ? new URL(WORKLET_PROCESSOR_URL, window.location.href).href
          : WORKLET_PROCESSOR_URL;
      await ctx.audioWorklet.addModule(workletHref);
      const worklet = new AudioWorkletNode(ctx, 'saarthi-pcm-processor');
      worklet.port.onmessage = (evt: MessageEvent<Float32Array>) => {
        if (evt.data instanceof Float32Array) {
          pushSamples(evt.data);
        }
      };
      source.connect(worklet);
      this.workletNode = worklet;

      this.active = true;
      this.startedAtMs = Date.now();
      this.autoStopTimer = setTimeout(() => {
        this.onAutoStop?.();
      }, this.maxDurationMs);
    } catch (err) {
      this.releaseHardware();
      const mapped = mapMediaErrorToSafeMessage(err);
      const out = new Error(mapped.message);
      out.name = mapped.code;
      throw out;
    }
  }

  public stop(): CapturedVoiceAudio {
    const wasActive = this.active;
    this.active = false;
    const elapsedMs = Math.max(0, Date.now() - this.startedAtMs);

    const capturedChunks = this.chunks;
    const sampleCount = this.totalSamples;
    const sourceRate = this.sourceSampleRate;

    this.chunks = [];
    this.totalSamples = 0;
    this.releaseHardware();

    if (!wasActive || sampleCount === 0) {
      throw new Error('No microphone audio was captured.');
    }

    const merged = new Float32Array(sampleCount);
    let offset = 0;
    for (const chunk of capturedChunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }

    const downsampled = downsampleTo16kHzMono(merged, sourceRate);
    const wavBytes = encodeWav16BitPcm(downsampled, TARGET_AUDIO_SAMPLE_RATE);

    if (wavBytes.length > MAX_WAV_PAYLOAD_BYTES) {
      throw new Error('Captured audio exceeds maximum 2 MB limit.');
    }

    const computedDurationMs = Math.round((downsampled.length / TARGET_AUDIO_SAMPLE_RATE) * 1000);
    const durationMs = computedDurationMs > 0 ? computedDurationMs : elapsedMs;

    if (durationMs < MIN_CAPTURE_DURATION_MS) {
      throw new Error('Recording was too short. Hold Push-to-Talk briefly while speaking.');
    }

    return {
      wavBytes,
      audioBase64: uint8ArrayToBase64(wavBytes),
      durationMs: Math.min(durationMs, MAX_CAPTURE_DURATION_MS),
    };
  }

  public abort(): void {
    this.active = false;
    this.chunks = [];
    this.totalSamples = 0;
    this.releaseHardware();
  }

  private releaseHardware(): void {
    if (this.autoStopTimer !== null) {
      clearTimeout(this.autoStopTimer);
      this.autoStopTimer = null;
    }
    if (this.workletNode) {
      this.workletNode.port.onmessage = null;
      this.workletNode.disconnect();
      this.workletNode = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    if (this.audioContext) {
      void this.audioContext.close().catch(() => {});
      this.audioContext = null;
    }
    this.onLevel?.(0);
  }
}
