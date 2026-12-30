// SPDX-License-Identifier: AGPL-3.0-only
// Line icons drawn for this app. They take the colour of the text around them.
import type { ReactNode } from "react";

function Svg({ children, fill = false }: { children: ReactNode; fill?: boolean }) {
  return (
    <svg
      className="icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false"
      fill={fill ? "currentColor" : "none"} stroke={fill ? "none" : "currentColor"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

export const IconInfo = () => <Svg><circle cx="12" cy="12" r="9" /><path d="M12 11v6" /><path d="M12 7.5v.01" /></Svg>;
export const IconX = () => <Svg><path d="M6 6l12 12M18 6L6 18" /></Svg>;
export const IconPlus = () => <Svg><path d="M12 5v14M5 12h14" /></Svg>;
export const IconMinus = () => <Svg><path d="M5 12h14" /></Svg>;
export const IconGlobe = () => <Svg><circle cx="12" cy="12" r="9" /><path d="M3 12h18" /><path d="M12 3c3 3.2 3 14.8 0 18c-3-3.200-3-14.800 0-18z" /></Svg>;
export const IconRotate = () => <Svg><path d="M20 12a8 8 0 1 1-2.6-5.900" /><path d="M20 4v4.500h-4.500" /></Svg>;
export const IconPlane = () => <Svg fill><path d="M12 2.200c.900 1.300 1.300 3.200 1.300 5.200l8 5v2l-8-2-.400 4.200 2.800 2.100v1.300L12 19l-3.700 1v-1.300l2.800-2.100-.400-4.200-8 2v-2l8-5c0-2 .400-3.900 1.300-5.200z" /></Svg>;
export const IconVoice = () => <Svg><path d="M4 9.500v5h3.500L12 18V6L7.500 9.500z" /><path d="M15.500 9a4.200 4.200 0 0 1 0 6" /><path d="M18 6.500a7.800 7.800 0 0 1 0 11" /></Svg>;
export const IconVoiceOff = () => <Svg><path d="M4 9.500v5h3.500L12 18V6L7.500 9.500z" /><path d="M16 9.500l5 5M21 9.500l-5 5" /></Svg>;
export const IconBell = () => <Svg><path d="M6 16.500V11a6 6 0 0 1 12 0v5.500l1.500 1.500h-15z" /><path d="M10 20.500a2.200 2.200 0 0 0 4 0" /></Svg>;
export const IconPlay = () => <Svg fill><path d="M8 5.500v13l11-6.500z" /></Svg>;
export const IconStop = () => <Svg fill><rect x="6.500" y="6.500" width="11" height="11" rx="1.500" /></Svg>;
export const IconChevron = () => <Svg><path d="M6 9l6 6 6-6" /></Svg>;

/** Renbode's mark: a runner carrying the globe. The colours are the mark's own. */
export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="6.5 -3.5 200 200" aria-hidden="true" focusable="false">
      <path
        fill="none" stroke="#F8FAFC" strokeWidth="13" strokeLinecap="round" strokeLinejoin="round"
        d="M150.7 81.4L125.3 90.6L104 74L77.3 77.8L59.2 97.9M104 74L84 114M114.6 151.7L121 115.3L84 114L65.5 146L32 161.6"
      />
      <circle cx="115" cy="47" r="12" fill="#F8FAFC" />
      <g transform="translate(163.1 50.8)" fill="none" stroke="#06B6D4" strokeWidth="5">
        <circle r="25" />
        <path d="M0-23C-15-12-15 12 0 23C15 12 15-12 0-23M-25 0H25" />
      </g>
    </svg>
  );
}
