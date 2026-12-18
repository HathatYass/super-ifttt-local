// Eventos motor → UI (los reenvía sidecar.rs::handle_notification).
import { listen, type UnlistenFn } from '@tauri-apps/api/event';
import { mockListen } from './mock';
import type { EngineStatus, ExecutionUpdate, LicenseStatus, LogEvent } from './types';

declare const __MOCK_IPC__: boolean;

type Handler<T> = (payload: T) => void;

function on<T>(event: string, handler: Handler<T>): Promise<UnlistenFn> {
  if (__MOCK_IPC__) return Promise.resolve(mockListen(event, handler as Handler<unknown>));
  return listen<T>(event, (e) => handler(e.payload));
}

export const events = {
  engineStatus: (h: Handler<EngineStatus>) => on('engine://status', h),
  engineReady: (h: Handler<{ version: string; license: LicenseStatus }>) => on('engine://ready', h),
  logBatch: (h: Handler<{ events: LogEvent[] }>) => on('engine://log', h),
  execution: (h: Handler<ExecutionUpdate>) => on('engine://execution', h),
  license: (h: Handler<LicenseStatus>) => on('engine://license', h),
};
