import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export const THEMES = [
  { id: "dark", label: "Dark", base: "dark", swatch: "#0f1419" },
  { id: "light", label: "Light", base: "light", swatch: "#f5f7fa" },
  { id: "midnight", label: "Midnight Blue", base: "dark", swatch: "#0b1a33" },
  { id: "terminal", label: "Terminal Green", base: "dark", swatch: "#031208" },
  { id: "slate", label: "Slate", base: "light", swatch: "#e6e9ef" },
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
