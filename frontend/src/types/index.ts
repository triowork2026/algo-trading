export interface Health {
  status: string;
  database: boolean;
  live_trading_enabled: boolean;
  demo_mode: boolean;
  python_ui_enabled?: boolean;   // server PYTHON_UI_ENABLED; absent/false = hide everything Python-related
}
