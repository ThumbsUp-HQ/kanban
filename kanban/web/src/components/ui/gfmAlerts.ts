import type { CalloutVariant } from './Callout';

export interface GfmAlertSpec {
  variant: CalloutVariant;
  title: string;
}

const GFM_ALERT_MAP = {
  NOTE: { variant: 'info', title: 'Note' },
  TIP: { variant: 'tip', title: 'Tip' },
  IMPORTANT: { variant: 'important', title: 'Important' },
  WARNING: { variant: 'warning', title: 'Warning' },
  CAUTION: { variant: 'danger', title: 'Caution' },
} as const satisfies Record<string, GfmAlertSpec>;

const INVISIBLE_UNICODE_REGEX = /[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]/g;

/**
 * Parses a literal GFM alert marker (`[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`)
 * at the start of a text string after stripping invisible Unicode characters.
 * Requires whitespace or end-of-string after `]` so link syntax like `[!NOTE](javascript:...)` is rejected.
 */
export function parseGfmAlertMarker(raw: string): {
  spec: GfmAlertSpec;
  rest: string;
} | null {
  const cleaned = raw.replace(INVISIBLE_UNICODE_REGEX, '').trimStart();
  const match = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:[ \t]+([\s\S]*)|(?:\r?\n([\s\S]*))|$)/i.exec(
    cleaned,
  );
  if (!match) {
    return null;
  }
  const keyword = cleaned.slice(2, cleaned.indexOf(']')).toUpperCase() as keyof typeof GFM_ALERT_MAP;
  const spec = GFM_ALERT_MAP[keyword];
  const rest = (match[2] ?? match[3] ?? '').trimStart();
  return { spec, rest };
}
