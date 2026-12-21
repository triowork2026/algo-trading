import axios from "axios";

let csrf: string | null = sessionStorage.getItem("csrf");

export function setCsrf(token: string | null) {
  csrf = token;
  if (token) sessionStorage.setItem("csrf", token);
  else sessionStorage.removeItem("csrf");
}

export const api = axios.create({ baseURL: "/api/v1", withCredentials: true });

api.interceptors.request.use((cfg) => {
  if (csrf && cfg.method && !["get", "head", "options"].includes(cfg.method)) {
    cfg.headers.set("X-CSRF-Token", csrf);
  }
  return cfg;
});
