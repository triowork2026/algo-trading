import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

export const Loading = () => <div className="empty-state" role="status"><span className="spinner" /><div className="mt-2 small">Loading…</div></div>;
export const ErrorState = ({ message }: { message: string }) => <div className="alert alert-danger" role="alert">{message}</div>;
export const Empty = ({ message, title, icon = "inbox", children }: { message: string; title?: string; icon?: IconName; children?: ReactNode }) => (
  <div className="empty-state"><div className="icon"><Icon name={icon} /></div>{title && <h6>{title}</h6>}<div>{message}</div>{children}</div>
);
