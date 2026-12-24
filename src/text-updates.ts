import type { Entry } from './catalog';
export interface TextUpdate {
  script_id: string; entry_id: string; title: string; group_title: string | null;
  group_id?: string | null; order?: number | null; category_id: string; character_ids: string[]; pending: boolean;
  images: NonNullable<Entry['group_images']>; csv_path: string; line_count: number;
  updated_at: number | null; change_kind: 'added' | 'modified' | null; commit: string | null;
}
// Only recognized filename families are grouped without masterdata.
export function pendingStoryKey(id: string): string {
  const dearness = /^(adv_dear_[a-z0-9]+)_\d+(?:-\d+)*(-horizontal)?$/.exec(id);
  if (dearness) return dearness[1] + (dearness[2] || '');
  const match = /^(adv_(?:cidol-[a-z0-9]+-\d+-\d+|csprt-\d+-\d+))_\d+$/.exec(id)
    || /^(adv_pstory_\d+_[a-z0-9]+)_[a-z0-9-]+$/.exec(id)
    || /^(adv_pgrowth_\d+_[a-z0-9]+)_\d+(?:-\d+)*$/.exec(id)
    || /^(adv_pevent_\d+_[a-z0-9]+_(?:activity|school|sales))_\d+(?:-\d+)*$/.exec(id)
    || /^(adv_live_[a-z0-9]+_\d+)_(?:start|end)-\d+(?:-\d+)*$/.exec(id)
    || /^(adv_event_\d+)_(?:main|sub)-\d+(?:-\d+)?$/.exec(id)
    || /^(adv_event_highscore_introduction)-\d+$/.exec(id);
  return match?.[1] || id;
}
function hasChapterOrder(row: TextUpdate) {
  return row.category_id.startsWith('event.') || row.category_id === 'other.tutorial';
}
export function groupUpdates(rows: TextUpdate[]) {
  const groups = new Map<string, { id: string; title: string; items: TextUpdate[]; images: TextUpdate['images'] }>();
  for (const row of rows) {
    const family = row.pending ? pendingStoryKey(row.script_id) : row.group_id || row.group_title || row.script_id;
    const shared = row.pending || (row.group_id && hasChapterOrder(row));
    const key = JSON.stringify([row.pending, row.category_id, shared ? [] : [...row.character_ids].sort(), family]);
    let group = groups.get(key);
    if (!group) { group = { id: key, title: row.pending ? family : row.group_title || row.title, items: [], images: [] }; groups.set(key, group); }
    if (!group.items.some(item => item.script_id === row.script_id)) group.items.push(row);
    if (!group.images.length && row.images.length) group.images = row.images;
  }
  return [...groups.values()].map(group => ({
    ...group,
    character_ids: [...new Set(group.items.flatMap(item => item.character_ids))],
    items: group.items.sort((a,b) => {
      if (hasChapterOrder(a) && a.order != null && b.order != null && a.order !== b.order)
        return a.order - b.order;
      return a.script_id.localeCompare(b.script_id, 'ja', { numeric: true });
    }),
  }));
}
