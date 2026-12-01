import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const PLUGINS = [remarkGfm];
// Browsers load a picture by themselves. Text in a file could make the model write one whose
// address carries the chat to a stranger, so pictures are never shown.
const FORBIDDEN = ["img"];

/** Text written by the model. HTML in it is shown as text. */
export function Markdown({ text, components }: { text: string; components?: Components }) {
  return (
    <ReactMarkdown
      remarkPlugins={PLUGINS}
      disallowedElements={FORBIDDEN}
      components={components}
    >
      {text}
    </ReactMarkdown>
  );
}
