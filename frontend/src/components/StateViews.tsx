export const Loading = () => <div className="text-center p-4 text-secondary" role="status">Loading…</div>;
export const ErrorState = ({ message }: { message: string }) => <div className="alert alert-danger" role="alert">{message}</div>;
export const Empty = ({ message }: { message: string }) => <div className="text-center p-4 text-secondary">{message}</div>;
