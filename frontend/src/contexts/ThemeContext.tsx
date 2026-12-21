import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export const THEMES = [
  { id: "dark", label: "Dark", base: "dark", swatch: "#12161d", accent: "#4c8dff" },
  { id: "light", label: "Light", base: "light", swatch: "#ffffff", accent: "#2f66f0" },
  { id: "midnight", label: "Midnight Blue", base: "dark", swatch: "#0d1c3a", accent: "#38bdf8" },
  { id: "terminal", label: "Terminal Green", base: "dark", swatch: "#08170d", accent: "#2fd16a" },
  { id: "slate", label: "Slate", base: "light", swatch: "#f3f5f9", accent: "#4f46e5" },
] as const;
export type ThemeId = (typeof THEMES)[number]["id"];

interface ThemeState { theme: ThemeId; setTheme: (t: ThemeId) => void }
const Ctx = createContext<ThemeState>({ theme: "dark", setTheme: () => {} });

function initial(): ThemeId {
  const saved = localStorage.getItem("theme");
  return THEMES.some((t) => t.id === saved) ? (saved as ThemeId) : "dark";
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<ThemeId>(initial);
  useEffect(() => {
    const t = THEMES.find((x) => x.id === theme)!;
    document.documentElement.setAttribute("data-bs-theme", t.base); // Bootstrap base mode
    document.documentElement.setAttribute("data-theme", theme);     // our palette
    localStorage.setItem("theme", theme);
  }, [theme]);
  return <Ctx.Provider value={{ theme, setTheme }}>{children}</Ctx.Provider>;
}

export const useTheme = () => useContext(Ctx);
