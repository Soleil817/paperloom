"use client";

import { useEffect, useState } from "react";
import { applyTheme, currentTheme, type ThemeName } from "@/lib/theme";

/**
 * 主题切换：深海军蓝（默认）/ 雾灰。
 * 首屏由 layout 中的内联脚本设定，避免闪白。
 */
export default function ThemeToggle() {
  const [theme, setTheme] = useState<ThemeName>("dark");

  useEffect(() => {
    setTheme(currentTheme());
  }, []);

  function toggle() {
    const next: ThemeName = theme === "dark" ? "light" : "dark";
    setTheme(next);
    applyTheme(next);
  }

  return (
    <button
      type="button"
      onClick={toggle}
      className="icon-btn w-auto px-2 font-sans text-[11px]"
      title={theme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
      aria-label="切换主题"
    >
      <span aria-hidden="true" className="mr-1 font-mono">
        {theme === "dark" ? "◐" : "◑"}
      </span>
      {theme === "dark" ? "深蓝" : "雾灰"}
    </button>
  );
}
