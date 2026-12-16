export interface VoicePlayerOptions {
  createAudioContext?: () => AudioContext;
}

function base64ToArrayBuffer(b64: string): ArrayBuffer {
  const binary = atob(b64);
  const len = binary.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes.buffer;
}

/**
 * Plays synthesized WAV buffers sequentially using Web Audio API AudioBufferSourceNode,
 * supporting immediate millisecond interruption and clean resource disposal.
 */
export class VoiceAudioPlayer {
  private readonly makeContext: () => AudioContext;
  private context: AudioContext | null = null;
  private currentSource: AudioBufferSourceNode | null = null;
  private activePlaybackCancel: (() => void) | null = null;
  private activeGeneration = 0;

  public constructor(options: VoicePlayerOptions = {}) {
    this.makeContext = options.createAudioContext ?? (() => new AudioContext());
  }

  public isPlaying(): boolean {
    return this.currentSource !== null;
  }

  public async playWavBase64(audioBase64: string, generation: number): Promise<boolean> {
    if (generation !== this.activeGeneration) {
      return false;
    }
    this.stopCurrentNode();

    const ctx = this.ensureContext();
    if (ctx.state === 'suspended') {
      await ctx.resume();
    }

    const decoded = await ctx.decodeAudioData(base64ToArrayBuffer(audioBase64));
    if (generation !== this.activeGeneration) {
      return false;
    }

    return new Promise<boolean>((resolve) => {
      const source = ctx.createBufferSource();
      source.buffer = decoded;
      source.connect(ctx.destination);
      this.currentSource = source;

      let settled = false;
      const finish = (completed: boolean): void => {
        if (settled) {
          return;
        }
        settled = true;
        if (this.currentSource === source) {
          this.currentSource = null;
        }
        this.activePlaybackCancel = null;
        source.onended = null;
        try {
          source.disconnect();
        } catch {
          // Ignore disconnect errors on already torn down nodes.
        }
        resolve(completed);
      };

      this.activePlaybackCancel = () => {
        try {
          source.stop();
        } catch {
          // Ignore stop on unstarted or ended node.
        }
        finish(false);
      };

      source.onended = () => {
        finish(generation === this.activeGeneration);
      };

      source.start(0);
    });
  }

  public bumpGeneration(): number {
    this.activeGeneration += 1;
    this.stopCurrentNode();
    return this.activeGeneration;
  }

  public getGeneration(): number {
    return this.activeGeneration;
  }

  public stop(): void {
    this.activeGeneration += 1;
    this.stopCurrentNode();
  }

  public dispose(): void {
    this.stop();
    if (this.context) {
      void this.context.close().catch(() => {});
      this.context = null;
    }
  }

  private stopCurrentNode(): void {
    if (this.activePlaybackCancel) {
      this.activePlaybackCancel();
      this.activePlaybackCancel = null;
    }
    if (this.currentSource) {
      try {
        this.currentSource.stop();
      } catch {
        // Already stopped.
      }
      this.currentSource = null;
    }
  }

  private ensureContext(): AudioContext {
    if (!this.context) {
      this.context = this.makeContext();
    }
    return this.context;
  }
}
