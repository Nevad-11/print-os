import { createContext, useContext } from "react";

/**
 * Pages stay mounted (hidden) when the user goes to another tab, so files, forms and results are still
 * there when they come back. This tells a component whether its page is the one shown, so it can pause
 * work that only matters on screen (camera stream, 3D rendering, refetching on every engine event).
 */
export const PageActive = createContext(true);

export function usePageActive(): boolean {
  return useContext(PageActive);
}
