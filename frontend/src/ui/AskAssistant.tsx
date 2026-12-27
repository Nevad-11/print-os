import { post } from "../lib/api";
import { has } from "../lib/features";
import { tr } from "../lib/i18n";
import { go } from "../lib/router";
import { Icon } from "./Icon";
import { useAsync } from "./kit";

/** Opens a new conversation with the question ready to send. */
export function AskAssistant({ prompt, label = tr("Demander à l'assistant") }: { prompt: string; label?: string }) {
  const { busy, run } = useAsync();
  if (!has("assistant")) return null;
  return <button className="btn sm" disabled={busy} onClick={() => run(async () => {
    const c = await post("/assistant/conversations");
    sessionStorage.setItem(`printos.draft.${c.id}`, prompt);
    go(`assistant/${c.id}`);
  })}><Icon name="chat" size={15} />{label}</button>;
}
