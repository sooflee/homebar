export type ItemKind = 'food' | 'drink'

export function itemKind(item: { kind?: ItemKind | null }): ItemKind {
  return item.kind === 'food' ? 'food' : 'drink'
}

export function itemKindLabel(kind: ItemKind, plural = false): string {
  if (kind === 'food') return 'Food'
  return plural ? 'Drinks' : 'Drink'
}
