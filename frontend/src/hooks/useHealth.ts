import { useEffect, useState } from "react";
import { api } from "../services/api";
import type { Health } from "../types";

export function useHealth(intervalMs = 10000) {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = () =>
      api.get<Health>("/system/health")
        .then((r) => alive && (setHealth(r.data), setError(false)))
        .catch(() => alive && setError(true));
    load();
    const t = setInterval(load, intervalMs);
    return () => { alive = false; clearInterval(t); };
  }, [intervalMs]);
  return { health, error };
}
