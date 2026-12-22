// Reference renderer for a future signed lumenos-ui release. Not installed.
// Caller supplies only the authenticated local read-only feed, never a LAN URL.
// No HTML/Markdown interpreter, agent actions, links, images, or resource loads.
export function renderCards(document, root, feed, onDismiss) {
  const cards = feed?.schema === 1 && Array.isArray(feed.cards) ? feed.cards : [];
  const nodes = [];
  for (const card of cards.slice(0, 3)) {
    if (!card || typeof card.id !== 'string' || typeof card.client_id !== 'string' ||
        typeof card.title !== 'string' || typeof card.body !== 'string' ||
        !Array.isArray(card.items) || card.items.length > 10 ||
        card.items.some(item => typeof item !== 'string') ||
        !Number.isFinite(card.expires_in) || card.expires_in <= 0 || card.expires_in > 300) continue;
    const article = document.createElement('article');
    article.className = 'assistant-card';
    const source = document.createElement('p');
    source.className = 'assistant-source'; source.textContent = `From ${card.client_id}`;
    const title = document.createElement('h2'); title.textContent = card.title;
    const body = document.createElement('p'); body.textContent = card.body;
    const list = document.createElement('ul');
    for (const item of card.items) {
      const row = document.createElement('li'); row.textContent = item; list.append(row);
    }
    const dismiss = document.createElement('button');
    dismiss.type = 'button'; dismiss.textContent = 'Dismiss';
    dismiss.addEventListener('click', () => onDismiss(card.id));
    article.append(source, title, body, list, dismiss);
    nodes.push(article);
  }
  root.replaceChildren(...nodes);
  root.hidden = nodes.length === 0;
}
