/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MAP_STYLE_URL?: string;
  readonly VITE_SATELLITE_STYLE_URL?: string;
  readonly VITE_SATELLITE_CAPTURE_TIME?: string;
  readonly VITE_MAP_CENTER_LON?: string;
  readonly VITE_MAP_CENTER_LAT?: string;
  readonly VITE_MAP_ZOOM?: string;
  readonly VITE_WALKTHROUGH?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
