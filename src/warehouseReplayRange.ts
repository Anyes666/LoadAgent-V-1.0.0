import type {Model, Vehicle} from './warehouseState';
import {vehicleExitTime, type vehicleReplayTiming} from './centre3d/vehicleReplayTiming';

const DAY = 86400;
const UTC8 = 8 * 3600;
type Period = Pick<Model, 'start' | 'end'>;

function midnight(at: number) {
  return Math.floor((at + UTC8) / DAY) * DAY - UTC8;
}

// An archive ending exactly at midnight closes the last day at 24:00.
export function replayDayAt(run: Period, at: number) {
  const time = Math.min(run.end, Math.max(run.start, at));
  const day = midnight(time);
  return time === run.end && time === day && run.start < time ? day - DAY : day;
}

export function replayDays(run: Period) {
  const days: number[] = [];
  for (let day = midnight(run.start); day <= replayDayAt(run, run.end); day += DAY) days.push(day);
  return days;
}

export function replayRange(run: Period, day: number | null) {
  if (day === null) return {axisStart: run.start, axisEnd: run.end, start: run.start, end: run.end};
  const axisEnd = day + DAY;
  return {
    axisStart: day, axisEnd, start: Math.max(run.start, day),
    // Next day's 00:00 events belong to the next daily replay.
    end: run.end <= axisEnd ? run.end : axisEnd - .001,
  };
}

export type TripReplayWindow = Period & {trip: Vehicle; dockEntry?: number};

export function tripReplayWindows(vehicles: readonly Vehicle[], run: Period, day: Period,
  timing?: ReturnType<typeof vehicleReplayTiming>): TripReplayWindow[] {
  return vehicles.flatMap(trip => {
    if (trip.load_start == null) return [];
    const motion = timing?.dockWindows.get(trip.id);
    const start = Math.max(run.start, motion?.inbound ?? trip.arrival);
    const exit = trip.departure != null && trip.departure <= run.end ? vehicleExitTime(trip, timing) : undefined;
    const end = exit ?? Math.min(run.end, trip.loaded_at ?? run.end);
    if (start >= end || start > day.end || end <= day.start) return [];
    const dockEntry = motion?.enter ?? (timing?.timed ? trip.dock_start : trip.arrival);
    return [{trip, start, end, dockEntry}];
  }).sort((a, b) => a.start - b.start);
}

export function tripReplayPhase(window: TripReplayWindow, at: number) {
  const {trip, end, dockEntry} = window;
  if (trip.departure != null && at >= trip.departure) return at >= end ? '已驶离' : '驶离中';
  if (trip.loaded_at != null && at >= trip.loaded_at) return '装毕待发';
  if (trip.load_start != null && at >= trip.load_start) return '装车中';
  if (at < trip.arrival && (dockEntry == null || at < dockEntry)) return '进场中';
  return dockEntry != null && at >= dockEntry ? '靠台 / 待装' : '场内待靠台';
}
