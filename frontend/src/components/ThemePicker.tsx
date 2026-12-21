import { useEffect, useRef, useState } from "react";
import { THEMES, useTheme } from "../contexts/ThemeContext";
import { Icon } from "./Icon";

/** Labelled theme dropdown (radio group) — clear names and a live swatch preview for each palette. */
export function ThemePicker({ up = false }: { up?: boolean }) {
  const { theme, setTheme } = useTheme();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const cur = THEMES.find((t) => t.id === theme)!;

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  return (
    <div className="theme-picker" ref={ref}>
      <button type="button" className="theme-trigger" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="theme-swatch" style={{ background: cur.swatch, width: 18, height: 18, borderRadius: 5 }}><i style={{ background: cur.accent }} /></span>
        {cur.label}
      </button>
      {open && (
        <div className={`theme-menu ${up ? "up" : ""}`} role="radiogroup" aria-label="Theme">
          <div className="theme-menu-title">Appearance</div>
          {THEMES.map((t) => (
            <button key={t.id} type="button" role="radio" aria-checked={theme === t.id} aria-label={t.label} className="theme-option"
              onClick={() => { setTheme(t.id); setOpen(false); }}>
              <span className="theme-swatch" style={{ background: t.swatch }}><i style={{ background: t.accent }} /></span>
              <span><div className="tname">{t.label}</div><div className="tmode">{t.base === "dark" ? "Dark" : "Light"} theme</div></span>
              {theme === t.id && <Icon name="check" className="check" />}
            </button>))}
        </div>)}
    </div>
  );
}
