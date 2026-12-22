import React from 'react';
import classNames from 'classnames';

const CARD_VARIANTS = {
  default: 'bg-white/90 backdrop-blur-md border border-slate-200/85 rounded-2xl shadow-sm p-5 transition-all duration-200',
  elevated: 'bg-white border border-slate-200/90 rounded-2xl shadow-md shadow-[#062056]/5 p-5 transition-all duration-200 hover:shadow-lg hover:border-slate-300',
  subtle: 'bg-slate-50/90 border border-slate-200/80 rounded-2xl p-4 transition-colors',
  navy: 'bg-gradient-to-br from-[#062056] to-[#0B2F70] text-white border border-white/10 rounded-2xl shadow-md p-5',
};

/**
 * Brand-consistent surface container with semantic variants.
 */
export function Card({ className, variant = 'default', children, ...props }) {
  return (
    <div
      className={classNames(
        CARD_VARIANTS[variant] || CARD_VARIANTS.default,
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
}

// also provide default export for backwards compatibility
export default Card;
