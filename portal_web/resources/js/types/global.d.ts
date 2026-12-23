import type { Auth } from '@/types/auth';
import type { RigsStatus } from '@/types/portal';

declare module 'react' {
    interface InputHTMLAttributes<T> {
        passwordrules?: string;
    }
}

declare module '@inertiajs/core' {
    export interface InertiaConfig {
        sharedPageProps: {
            name: string;
            auth: Auth;
            rigsStatus: RigsStatus | null;
            sidebarOpen: boolean;
            // TEMPORARY dev tool, remove before rig deployment
            devApiRestart?: boolean;
            [key: string]: unknown;
        };
    }
}
