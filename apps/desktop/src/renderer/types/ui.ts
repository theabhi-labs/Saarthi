import type { ChatCitationItem } from '@shared/contracts';

export type NavSectionId =
  | 'home'
  | 'assistant'
  | 'conversations'
  | 'tasks'
  | 'files'
  | 'automations'
  | 'memory'
  | 'settings';

export type SettingsTabId =
  'general' | 'appearance' | 'ai-providers' | 'voice' | 'privacy' | 'permissions' | 'about';

export type VoiceVisualState =
  'idle' | 'listening' | 'processing' | 'speaking' | 'interrupted' | 'error';

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  isSimulated: boolean;
  provider?: string;
  model?: string;
  isStreaming?: boolean;
  isPartial?: boolean;
  citations?: ChatCitationItem[];
  attributionMode?: 'context_provided';
}

export interface ChatErrorState {
  message: string;
  retryable: boolean;
  lastPrompt?: string;
  code?: string;
}
