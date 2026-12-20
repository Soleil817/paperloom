import type { Metadata, Viewport } from "next";
import "katex/dist/katex.min.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "PaperLoom · 科研文献证据引擎",
  description:
    "PaperLoom 学术阅读 Agent：多模态 PDF 解析、混合检索抗幻觉问答、引用图谱基石文献挖掘、版本去重与中英对照阅读。",
  icons: { icon: "/favicon.svg" },
};

export const viewport: Viewport = {
  themeColor: "#060a1a",
  width: "device-width",
  initialScale: 1,
};

// 首屏主题：在 hydration 前把用户偏好写进 <html>，避免深/浅色闪烁
const THEME_BOOTSTRAP = `try{var t=localStorage.getItem('paperloom-theme');document.documentElement.dataset.theme=t==='light'?'light':'dark';}catch(e){document.documentElement.dataset.theme='dark';}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" data-theme="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
