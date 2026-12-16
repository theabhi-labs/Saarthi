import fs from 'node:fs/promises';
import path from 'node:path';
import { DEFAULT_UI_PREFERENCES, type UiPreferences } from '../shared/contracts';
import { validatePreferencesPatch } from './security';

/**
 * Persists strictly non-sensitive UI preferences in Electron's userData directory.
 * Never stores secrets, API keys, or mock conversation history.
 */
export class PreferencesStore {
  private readonly filePath: string;
  private cache: UiPreferences | null = null;

  public constructor(userDataDir: string) {
    this.filePath = path.join(userDataDir, 'ui-preferences.json');
  }

  public getSnapshot(): UiPreferences {
    return this.cache ? { ...this.cache } : { ...DEFAULT_UI_PREFERENCES };
  }

  public async load(): Promise<UiPreferences> {
    if (this.cache !== null) {
      return { ...this.cache };
    }
    try {
      const raw = await fs.readFile(this.filePath, 'utf-8');
      const parsed: unknown = JSON.parse(raw);
      const validPatch = validatePreferencesPatch(parsed);
      this.cache = { ...DEFAULT_UI_PREFERENCES, ...validPatch };
    } catch {
      this.cache = { ...DEFAULT_UI_PREFERENCES };
    }
    return { ...this.cache };
  }

  public async update(rawPatch: unknown): Promise<UiPreferences> {
    const validPatch = validatePreferencesPatch(rawPatch);
    const current = await this.load();
    const next: UiPreferences = { ...current, ...validPatch };
    await this.writeAtomic(next);
    this.cache = next;
    return { ...next };
  }

  private async writeAtomic(prefs: UiPreferences): Promise<void> {
    const dir = path.dirname(this.filePath);
    await fs.mkdir(dir, { recursive: true });
    const tempPath = `${this.filePath}.tmp`;
    await fs.writeFile(tempPath, JSON.stringify(prefs, null, 2), 'utf-8');
    await fs.rename(tempPath, this.filePath);
  }
}
