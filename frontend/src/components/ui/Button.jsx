import * as React from 'react';
import { cva } from 'class-variance-authority';
import { cn } from '../../utils/cn';

const buttonVariants = cva(
  // ensure anchor buttons don't show text decoration (underline) on hover or by default
  'inline-flex items-center justify-center rounded-xl text-sm font-semibold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0B2F70] focus-visible:ring-offset-2 disabled:opacity-50 disabled:pointer-events-none active:scale-[0.99] no-underline hover:no-underline',
  {
    variants: {
      variant: {
        default: 'bg-[#062056] text-white shadow-sm hover:bg-[#0B2F70] hover:shadow',
        lime: 'bg-[#84F500] text-[#062056] font-bold shadow-sm hover:bg-[#95FF1A]',
        destructive: 'bg-rose-600 text-white shadow-sm hover:bg-rose-700',
        danger: 'border border-rose-200 bg-rose-50/70 text-rose-700 hover:bg-rose-600 hover:text-white hover:border-rose-600',
        outline: 'border border-slate-200 bg-white text-[#062056] shadow-sm hover:bg-slate-50 hover:border-slate-300',
        secondary: 'bg-slate-100 text-slate-700 hover:bg-slate-200/80',
        ghost: 'bg-transparent hover:bg-slate-100 text-[#062056]',
        link: 'underline-offset-4 hover:underline text-[#0B2F70]',
      },
      size: {
        default: 'h-10 px-4',
        sm: 'h-8 px-3 text-xs rounded-lg',
        lg: 'h-11 px-6',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
);

// props are forwarded to the underlying element; variant/size accepted and callers
// can override the rendered element via the `as` prop (e.g. use Link for
// client‑side navigation).
const Button = React.forwardRef(
  ({ className, variant, size, as: Component = 'button', ...props }, ref) => {
    return (
      <Component
        className={cn(buttonVariants({ variant, size, class: className }))}
        ref={ref}
        {...props}
      />
    );
  }
);
Button.displayName = 'Button';

export { Button, buttonVariants };
