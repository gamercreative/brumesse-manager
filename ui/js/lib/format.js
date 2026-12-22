// Splits a message into prose and ``` code blocks: [{type: "prose" | "code", text, lang}].
// A fence that is still open (the answer is being written) is code up to the end.
export function splitBlocks(text) {
  const src = String(text ?? "");
  const blocks = [];
  // The line breaks next to a fence belong to the fence, not to the text around it.
  const prose = (s, beforeCode) => {
    if (blocks.length) s = s.replace(/^\r?\n/, "");
    if (beforeCode) s = s.replace(/\r?\n$/, "");
    if (s) blocks.push({ type: "prose", text: s, lang: "" });
  };
  const code = (s, info) => blocks.push({ type: "code", text: s, lang: (info || "").trim().split(/\s+/)[0] });
  const re = /```(?:([^\r\n`]*)\r?\n)?([\s\S]*?)```/g;
  let pos = 0, m;
  while ((m = re.exec(src)) !== null) {
    prose(src.slice(pos, m.index), true);
    code(m[2].replace(/\r?\n$/, ""), m[1]);
    pos = re.lastIndex;
  }
  const tail = src.slice(pos), fence = tail.indexOf("```");
  if (fence === -1) {
    prose(tail, false);
    return blocks;
  }
  prose(tail.slice(0, fence), true);
  const open = tail.slice(fence + 3), info = /^([^\r\n`]*)\r?\n/.exec(open);
  code(info ? open.slice(info[0].length) : open, info && info[1]);
  return blocks;
}
