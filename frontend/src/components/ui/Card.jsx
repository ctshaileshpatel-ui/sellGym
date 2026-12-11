import React from 'react';
import classNames from 'classnames';

/**
 * Simple white card container with padding and rounded corners.
 * Additional className will be merged.
 */
export function Card({ className, children, ...props }) {
  return (
    <div
      className={classNames(
        'bg-white/85 backdrop-blur-md border border-slate-200/80 rounded-2xl shadow-sm p-5 transition-all duration-200 hover:border-slate-300/90 hover:shadow-md',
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
