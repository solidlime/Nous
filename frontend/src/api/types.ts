/** Nous WebUI v5 API 型定義。サーバー応答の形は既存バックエンド契約に揃える。 */

export interface PersonaListResponse {
  personas: Array<string | { id: string; [k: string]: unknown }>;
  roles?: Record<string, string>;
  models?: Record<string, string>;
  names?: Record<string, string>;
  faces?: Record<string, string>;
}

export interface ContextState {
  emotion?: string;
  emotion_intensity?: number;
  environment?: string;
  appearance?: string;
  last_conversation_time?: string;
  last_state_update?: string;
  last_checked_at?: string;
  fatigue?: number | null;
  warmth?: number | null;
  arousal?: number | null;
  heart_rate?: number | null;
  pain?: number | null;
  [k: string]: unknown;
}

export interface OverviewStats {
  total_count?: number;
  linked_ratio?: number;
  place_since?: string | null;
  environment?: string | null;
  fatigue?: number | null;
  warmth?: number | null;
  arousal?: number | null;
  heart_rate?: number | null;
  pain?: number | null;
  [k: string]: unknown;
}

export interface OverviewWikiSummary {
  pages?: number;
  projects?: number;
  reading?: Array<{ slug: string; title?: string; updated?: string }>;
}

export interface OverviewResponse {
  persona?: string;
  stats?: OverviewStats;
  context?: ContextState;
  state_memories?: Record<string, { content?: string; [k: string]: unknown }>;
  wiki?: OverviewWikiSummary;
  [k: string]: unknown;
}

export interface RelationshipItem {
  peer_id?: string;
  target?: string;
  trust?: number;
  affinity?: number;
  status?: string;
  updated_at?: string;
  current?: boolean;
  [k: string]: unknown;
}

export interface RelationshipsResponse {
  persona?: string;
  peer?: string | null;
  relationships: RelationshipItem[];
  [k: string]: unknown;
}

export interface MetricsResponse {
  search?: { count?: number };
  tools?: { count?: number };
  wiki?: { edit?: number; read?: number };
  scopes?: Record<string, string>;
  [k: string]: unknown;
}

export interface RecentResponse {
  persona?: string;
  recent: MemoryItem[];
  [k: string]: unknown;
}

export interface MemoryItem {
  key?: string;
  content?: string;
  summary?: string;
  importance?: number;
  emotion?: string;
  emotion_intensity?: number;
  tags?: string[];
  privacy_level?: string;
  lifecycle_status?: string;
  created_at?: string;
  updated_at?: string;
  [k: string]: unknown;
}

export interface MemoriesPageResponse {
  persona?: string;
  memories: MemoryItem[];
  total?: number;
  total_count?: number;
  total_pages?: number;
  page?: number;
  limit?: number;
  offset?: number;
  [k: string]: unknown;
}

export interface SearchResultItem {
  memory: MemoryItem;
  score?: number;
  source?: string;
  [k: string]: unknown;
}

export interface SearchResponse {
  query?: string;
  results: SearchResultItem[];
  next_offset?: number | null;
  [k: string]: unknown;
}

export interface Observation {
  id?: string;
  key?: string;
  persona?: string;
  content?: string;
  context?: ContextState;
  summary?: string;
  emotion?: string;
  importance?: number;
  tags?: string[];
  created_at?: string;
  [k: string]: unknown;
}

export interface GraphNode {
  key: string;
  kind?: string;
  label?: string;
  content?: string;
  emotion?: string;
  importance?: number;
  mention_count?: number;
  tags?: string[];
  [k: string]: unknown;
}

export interface GraphEdge {
  source: string;
  target: string;
  type?: string;
  relation?: string;
  [k: string]: unknown;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  node_count?: number;
  edge_count?: number;
  [k: string]: unknown;
}

export interface WikiPageSummary {
  slug: string;
  title?: string;
  category?: string;
  project?: string;
  updated?: string;
  sources?: string[];
  links?: Array<string | { slug: string }>;
  [k: string]: unknown;
}

export interface WikiListResponse {
  pages: WikiPageSummary[];
  [k: string]: unknown;
}

export interface WikiPageDetail extends WikiPageSummary {
  content?: string;
  body?: string;
  backlinks?: Array<string | { slug: string }>;
  [k: string]: unknown;
}

export interface ProjectContext {
  persona?: string;
  project?: string;
  tag?: string;
  counts?: {
    memories?: number;
    decisions?: number;
    open_questions?: number;
    wiki?: number;
  };
  decisions?: MemoryItem[];
  open_questions?: MemoryItem[];
  wiki?: WikiPageSummary[];
  timeline?: MemoryItem[];
  [k: string]: unknown;
}

export interface EquipmentSlot {
  [slot: string]: string | null | undefined;
}

export interface EquipmentResponse {
  persona?: string;
  equipment?: EquipmentSlot;
  appearance?: string;
  [k: string]: unknown;
}

export interface Item {
  item_name: string;
  name?: string;
  category?: string;
  description?: string;
  visual_desc?: string;
  quantity?: number;
  slot?: string;
  [k: string]: unknown;
}

export interface ItemsResponse {
  persona?: string;
  items: Item[];
  [k: string]: unknown;
}

export interface SettingField {
  value: unknown;
  default_value?: unknown;
  source?: string;
  hot_reload?: boolean;
  description?: string;
  masked?: boolean;
  label?: string;
  desc?: string;
  [k: string]: unknown;
}

export type SettingsResponse = Record<string, Record<string, SettingField>>;

export interface SettingsApiResponse {
  settings: SettingsResponse;
  [k: string]: unknown;
}

export interface DiagnosticsResponse {
  warnings?: Array<{
    code?: string;
    severity?: string;
    message?: string;
    hint?: string;
  }>;
  [k: string]: unknown;
}

export interface ReloadStatus {
  reload_status?: Record<string, unknown>;
  status?: string;
  reloading?: boolean;
  [k: string]: unknown;
}

export interface AgentSettings {
  name?: string;
  model?: string;
  role?: string;
  face?: string;
  disabled_tools?: string[];
  enabled_skills?: string[];
  system_prompt?: string;
  [k: string]: unknown;
}

export interface McpServer {
  id: string;
  name: string;
  transport?: "http" | "stdio" | string;
  url?: string;
  command?: string;
  args?: string[];
  headers?: Record<string, string>;
  enabled?: boolean;
  [k: string]: unknown;
}

export interface McpServersResponse {
  servers: McpServer[];
  assignments?: Record<string, string[]>;
  [k: string]: unknown;
}

export interface SkillItem {
  name: string;
  description?: string;
  enabled?: boolean;
  [k: string]: unknown;
}

export interface HealthResponse {
  status?: string;
  services?: Record<string, string>;
  [k: string]: unknown;
}
