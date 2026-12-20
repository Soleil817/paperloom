/**
 * Server-Sent Events 客户端解析器。
 *
 * 后端 /api/chat/stream 是 POST 接口，无法使用 EventSource，
 * 因此这里基于 fetch + ReadableStream 手写解析：
 * - 按 SSE 规范以空行（\n\n）切分事件块；
 * - 处理跨 chunk 断裂的事件（缓冲区保留未完成片段）；
 * - 归一化 CRLF，支持同一事件多行 data（以 \n 拼接）。
 */

export interface SSEMessage {
  event: string;
  data: string;
}

/** 解析单个事件块（不含尾部的空行）。 */
export function parseEventBlock(raw: string): SSEMessage | null {
  if (!raw.trim()) return null;
  const lines = raw.split("\n");
  let event = "message";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") dataLines.push(value);
  }

  if (dataLines.length === 0) return null;
  return { event, data: dataLines.join("\n") };
}

/**
 * 消费一个 text/event-stream 响应，逐条回调。
 * 返回时代表流已正常结束；中断会以异常抛出（AbortError 由调用方忽略）。
 */
export async function consumeSSE(
  response: Response,
  onMessage: (message: SSEMessage) => void
): Promise<void> {
  const body = response.body;
  if (!body) throw new Error("后端未返回事件流（response.body 为空）");
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const drain = (flush: boolean): void => {
    buffer = buffer.replace(/\r\n/g, "\n");
    let index = buffer.indexOf("\n\n");
    while (index >= 0) {
      const raw = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      const message = parseEventBlock(raw);
      if (message) onMessage(message);
      index = buffer.indexOf("\n\n");
    }
    if (flush) {
      const tail = parseEventBlock(buffer);
      buffer = "";
      if (tail) onMessage(tail);
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    drain(false);
  }
  buffer += decoder.decode();
  drain(true);
}
