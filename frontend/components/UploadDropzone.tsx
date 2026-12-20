"use client";

import { useCallback, useRef, useState } from "react";
import { describeError, uploadPaper, type PaperMeta } from "@/lib/api";
import { classNames } from "@/lib/format";
import { Spinner } from "./ui";

/** PDF 入囗：拖拽或点选上传，单个文件走 multipart 提交。 */
export default function UploadDropzone({
  onUploaded,
}: {
  onUploaded: (paper: PaperMeta) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const upload = useCallback(
    async (file: File) => {
      if (!file.name.toLowerCase().endsWith(".pdf")) {
        setError("仅支持 PDF 文件。");
        return;
      }
      setError(null);
      setUploading(file.name);
      try {
        const paper = await uploadPaper(file);
        onUploaded(paper);
      } catch (err) {
        setError(describeError(err));
      } finally {
        setUploading(null);
        if (inputRef.current) inputRef.current.value = "";
      }
    },
    [onUploaded]
  );

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          const file = event.dataTransfer.files?.[0];
          if (file) void upload(file);
        }}
        className={classNames(
          "cursor-pointer rounded border border-dashed px-4 py-6 text-center transition-colors",
          dragging ? "border-accent bg-accent-soft" : "border-rule-strong bg-raised hover:bg-sunken"
        )}
      >
        {uploading ? (
          <Spinner label={`解析中 · ${uploading}`} />
        ) : (
          <>
            <span
              className="mx-auto mb-2.5 flex h-9 w-9 items-center justify-center rounded-sm border font-mono text-[9px] tracking-[0.08em] text-accent"
              style={{ borderColor: "var(--accent-line)", background: "var(--accent-soft)" }}
              aria-hidden="true"
            >
              PDF
            </span>
            <p className="font-serif text-[13.5px] text-ink">拖拽 PDF 至此，或点击选择文件</p>
            <p className="mt-1.5 text-[11px] leading-relaxed text-ink-faint">
              单文件上限 200 MB · 自动完成版面解析、双栏判定、扫描件识别与分块索引
            </p>
          </>
        )}
      </div>

      <input
        ref={inputRef}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void upload(file);
        }}
      />

      {error ? <p className="mt-2 text-[11.5px] leading-relaxed text-err">{error}</p> : null}
    </div>
  );
}
