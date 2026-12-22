// Which box a pointer is on. System slots paint above the boxes, so a pointer on an unselected
// slot goes to the box under it, if any; a selected slot keeps the pointer so it can be dragged
// across boxes.
export interface BoxHit {
  element: HTMLElement;
  /** The box id (data-id). */
  id: string;
  /** The resize handle's edges (e.g. "nw"), or '' for the box itself. */
  edge: string;
}

const boxOf = (node: Element | null) => node?.closest<HTMLElement>('.fe-box') ?? null;

export function boxUnderPointer(target: EventTarget | null, x: number, y: number): BoxHit | null {
  const node = target instanceof Element ? target : null;
  let element = boxOf(node);
  if (!element) return null;
  if (element.dataset.kind === 'slot' && element.getAttribute('aria-pressed') !== 'true') {
    const under = document
      .elementsFromPoint(x, y)
      .map(boxOf)
      .find((box) => box && box.dataset.kind !== 'slot');
    if (under) element = under;
  }
  const edge =
    node instanceof HTMLElement && element.contains(node) ? (node.dataset.edge ?? '') : '';
  return { element, id: element.dataset.id ?? '', edge };
}
