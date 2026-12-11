import BrandLogo from './BrandLogo';

export default function SplashScreen() {
  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-gradient-to-br from-slate-50 via-white to-lime-50/40">
      <div className="animate-pulse">
        <BrandLogo variant="full" />
      </div>
    </div>
  );
}
