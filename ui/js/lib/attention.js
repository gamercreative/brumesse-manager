// Decides what is worth a notification, from the chat turns in a machine's status.

const ENDED = { done: "Finished", failed: "Failed", interrupted: "Interrupted" };  // you stopped a stopped one yourself

// A linked machine's answer can hold anything.
const list = (x) => (Array.isArray(x) ? x.filter((o) => o && typeof o === "object") : []);

// before: Map of turn id -> status as last seen, or null the first time, when nothing is news.
// Returns {seen, notes: [{title, text}]}; seen is null while the machine sends no turns (chat is off).
export function chatNews(before, sent) {
  if (!Array.isArray(sent)) return { seen: null, notes: [] };
  const turns = list(sent);
  const seen = new Map(turns.map((t) => [t.id, t.status]));
  const notes = [];
  if (before) {
    for (const t of turns) {
      if (before.get(t.id) === t.status) continue;
      const title = t.status === "waiting_approval" ? "Waiting for your approval" : ENDED[t.status];
      if (title) notes.push({ title, text: String(t.title || "New chat") });
    }
  }
  return { seen, notes };
}

// How many things on a machine wait for you: approvals, and the open alerts of its health checks.
// Alerts of a linked machine are among this machine's own already, so of that one only approvals count.
export function waitingCount(status, linked = false) {
  if (!status) return 0;
  return list(status.chat_turns).filter((t) => t.status === "waiting_approval").length + (linked ? 0 : list(status.alerts).length);
}
