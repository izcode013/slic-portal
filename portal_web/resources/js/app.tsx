import { createInertiaApp } from '@inertiajs/react';
import { Toaster } from '@/components/ui/sonner';
import { TooltipProvider } from '@/components/ui/tooltip';
import { initializeTheme } from '@/hooks/use-appearance';
import AppLayout from '@/layouts/app-layout';
import AuthLayout from '@/layouts/auth-layout';
import SettingsLayout from '@/layouts/settings/layout';
import { configureEcho } from '@laravel/echo-react';

configureEcho({
    broadcaster: 'reverb',
    // Follow the address the page was opened on, so a colleague on the LAN
    // gets live updates instead of trying their own localhost. Port/scheme
    // still come from the Vite build (LAN launcher sets VITE_REVERB_*).
    ...(typeof window !== 'undefined'
        ? {
              wsHost: window.location.hostname,
              wsPort: Number(import.meta.env.VITE_REVERB_PORT) || 8080,
              wssPort: Number(import.meta.env.VITE_REVERB_PORT) || 8080,
              forceTLS: window.location.protocol === 'https:',
              enabledTransports: ['ws', 'wss'],
          }
        : {}),
});

const appName = import.meta.env.VITE_APP_NAME || 'Laravel';

void createInertiaApp({
    title: (title) => (title ? `${title} - ${appName}` : appName),
    layout: (name) => {
        switch (true) {
            case name === 'welcome':
                return null;
            case name.startsWith('auth/'):
                return AuthLayout;
            case name.startsWith('settings/'):
                return [AppLayout, SettingsLayout];
            default:
                return AppLayout;
        }
    },
    strictMode: true,
    withApp(app) {
        return (
            <TooltipProvider delayDuration={0}>
                {app}
                <Toaster />
            </TooltipProvider>
        );
    },
    progress: {
        color: '#4B5563',
    },
});

// This will set light / dark mode on load...
initializeTheme();
