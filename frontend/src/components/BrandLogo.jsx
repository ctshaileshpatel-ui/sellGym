import React from 'react';

export function SellGymMark({ className = 'h-8 w-8', darkBg = false }) {
  const strokeColor = darkBg ? '#E2ECFF' : '#062056';
  const ringColor = darkBg ? '#06183D' : '#062056';
  return (
    <svg
      viewBox="0 0 128 128"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M96 31H56C35 31 24 41 24 54C24 66 33 73 48 73H74C82 73 86 76 86 81C86 87 79 92 65 92H30"
        stroke={strokeColor}
        strokeWidth="15"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M44 55H72C90 55 102 64 102 78C102 93 88 103 65 103H30"
        stroke={strokeColor}
        strokeWidth="14"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="96" cy="31" r="14" fill="#84F500" stroke={ringColor} strokeWidth="6" />
      <circle cx="44" cy="55" r="12" fill="#84F500" stroke={ringColor} strokeWidth="5.5" />
      <circle cx="30" cy="99" r="14" fill="#84F500" stroke={ringColor} strokeWidth="6" />
    </svg>
  );
}

/**
 * Brand wordmark + icon lockup matching the sellGym brand identity.
 * - variant="sidebar": compact horizontal lockup for the dark navy sidebar
 * - variant="full": centered lockup with "Sales, on autopilot." tagline
 */
export default function BrandLogo({ variant = 'full', collapsed = false, darkBg = false }) {
  if (variant === 'sidebar') {
    return (
      <div className="flex items-center gap-2.5 select-none">
        <SellGymMark className="h-8 w-8 shrink-0" darkBg />
        {!collapsed && (
          <div className="flex flex-col leading-none">
            <span className="text-[20px] font-extrabold tracking-tight text-white">
              sell<span className="text-[#84F500]">G</span>ym
            </span>
            <span className="text-[9.5px] font-medium tracking-wide text-slate-300/80 mt-0.5">
              Sales, on autopilot.
            </span>
          </div>
        )}
      </div>
    );
  }

  const textColor = darkBg ? 'text-white' : 'text-[#062056]';
  const taglineColor = darkBg ? 'text-slate-300' : 'text-[#062056]/80';

  return (
    <div className="inline-flex flex-col items-center select-none">
      <div className="flex items-center gap-3">
        <SellGymMark className="h-11 w-11 shrink-0" darkBg={darkBg} />
        <div className="flex flex-col items-start">
          <span className={`text-[34px] leading-none font-extrabold tracking-tight ${textColor}`}>
            sell<span className="text-[#84F500]">G</span>ym
          </span>
          <span className={`text-[12.5px] font-medium tracking-wide mt-1 ${taglineColor}`}>
            Sales, on autopilot.
          </span>
        </div>
      </div>
    </div>
  );
}
