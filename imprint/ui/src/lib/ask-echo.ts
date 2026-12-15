/** A question asked from the top row's Echo menu, on its way to the Chat page.
 * It is handed over in memory, not in the address: what a person asks stays out
 * of the browser's history, and a reload of Chat does not ask it again. */
let waiting: string | null = null;
const listeners = new Set<() => void>();

/** Ask in a new chat: at once when Chat is open, else as soon as it opens. */
export function askEcho(question: string) {
  waiting = question;
  listeners.forEach((listener) => listener());
}

/** Answer questions from the menu while Chat is open, the one that opened it first. */
export function onAsked(answer: (question: string) => void): () => void {
  const take = () => {
    if (waiting === null) return;
    const question = waiting;
    waiting = null;
    answer(question);
  };
  listeners.add(take);
  take();
  return () => { listeners.delete(take); };
}
