// What the Chat page works out from the server's answers, without a browser.

export function ordinal(n) {
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return n + "th";
  return n + ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
}

// Each queued message's own place in line: turn id -> 1, 2, ... Two messages of one chat have two places.
export function queuePlaces(queue) {
  return new Map(((queue && queue.queued) || []).map((q) => [q.turn_id, q.position]));
}

// The chats that match a search: [{chat, snippet}], in the order of the list. `found` is the machine's
// own search ([{id, snippet}]), which also looks inside messages; null while that answer isn't there.
export function filterChats(chats, query, found) {
  const needle = query.trim().toLowerCase();
  if (!needle) return chats.map((chat) => ({ chat, snippet: "" }));
  const snippets = new Map((found || []).map((f) => [f.id, String(f.snippet || "")]));
  return chats
    .filter((c) => snippets.has(c.id) || String(c.title || "").toLowerCase().includes(needle))
    .map((chat) => ({ chat, snippet: snippets.get(chat.id) || "" }));
}
