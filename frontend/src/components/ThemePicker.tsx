import { THEMES, useTheme } from "../contexts/ThemeContext";

export function ThemePicker() {
  const { theme, setTheme } = useTheme();
  return (
    <div className="theme-picker d-flex align-items-center gap-1" role="radiogroup" aria-label="Theme">
      {THEMES.map((t) => (
        <button key={t.id} type="button" role="radio" aria-checked={theme === t.id} title={t.label}
          aria-label={t.label} className={`theme-dot ${theme === t.id ? "active" : ""}`}
          style={{ background: t.swatch }} onClick={() => setTheme(t.id)} />
      ))}
    </div>
  );
}
