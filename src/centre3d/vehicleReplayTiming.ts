import type {Model, Vehicle} from '../warehouseState';

const DOCK_TRAVEL_SECONDS = 16;
const DOCK_EXIT_SECONDS = 12;
export const LEGACY_EXIT_SECONDS = 18;

export function vehicleReplayTiming(model: Model) {
  const fourLane = model.scope === 'FOUR_LANE_EXPERIMENT';
  const paired = model.business.experiment?.forklifts_per_dock === 2;
  const timed = paired || (fourLane || model.scope === 'SOCIAL_SEVEN_V11' || model.business.strategy === 'COST_V2')
    && model.tasks.some(task => task.path?.length);
  const dockWindows = new Map<string, {inbound: number; enter: number; ready: number; exit: number}>();
  const nextDockReady = new Map<string, number>();

  if (timed && fourLane) {
    const cleared = new Map<number, number>();
    const calls = new Map(model.events.filter(event => event.kind === 'CALLED').map(event => [event.vehicle_id, event.at]));
    for (const trip of [...model.vehicles].sort((a,b) => (a.dock_start ?? Infinity) - (b.dock_start ?? Infinity))) {
      if (trip.dock_start == null) continue;
      const enter = Math.max(trip.arrival, trip.dock_start - DOCK_TRAVEL_SECONDS, cleared.get(trip.dock) ?? -Infinity);
      const ready = Math.max(enter + DOCK_TRAVEL_SECONDS, trip.dock_ready ?? trip.dock_start);
      const exit = (trip.departure ?? Infinity) + DOCK_EXIT_SECONDS;
      const inbound = Math.max(calls.get(trip.id) ?? trip.arrival, trip.arrival - DOCK_TRAVEL_SECONDS);
      dockWindows.set(trip.id, {inbound, enter, ready, exit});
      cleared.set(trip.dock, exit);
    }
  } else if (timed) {
    for (const trip of model.vehicles) {
      if (trip.departure == null) continue;
      nextDockReady.set(trip.id, Math.min(...model.vehicles.filter(other => other.id !== trip.id
        && other.dock === trip.dock && other.dock_start != null && other.dock_start >= trip.departure!)
        .map(other => Math.max(other.dock_start!, other.dock_ready ?? other.dock_start!))));
    }
  }
  return {timed, dockWindows, nextDockReady};
}

export function vehicleExitTime(trip: Vehicle, timing?: ReturnType<typeof vehicleReplayTiming>) {
  if (trip.departure == null) return undefined;
  if (!timing?.timed) return trip.departure + LEGACY_EXIT_SECONDS;
  return timing.dockWindows.get(trip.id)?.exit
    ?? Math.min(trip.departure + DOCK_EXIT_SECONDS, timing.nextDockReady.get(trip.id) ?? Infinity);
}
