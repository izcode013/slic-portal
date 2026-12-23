import { usePage } from '@inertiajs/react';
import { ChevronsUpDown, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
    SidebarMenu,
    SidebarMenuButton,
    SidebarMenuItem,
    useSidebar,
} from '@/components/ui/sidebar';
import { Spinner } from '@/components/ui/spinner';
import { UserInfo } from '@/components/user-info';
import { UserMenuContent } from '@/components/user-menu-content';
import { useIsMobile } from '@/hooks/use-mobile';
import { sendJson } from '@/lib/http';

// TEMPORARY dev tool, remove before rig deployment
type RestartState =
    | { status: 'idle' }
    | { status: 'busy' }
    | { status: 'ok'; message: string }
    | { status: 'error'; message: string };

const POLL_TIMEOUT_MS = 30_000;
const POLL_INTERVAL_MS = 1_000;
const INITIAL_RELOAD_DELAY_MS = 1_500;
const OK_DISPLAY_MS = 3_000;

// TEMPORARY dev tool, remove before rig deployment
function DevRestartApiButton({
    state,
    setState,
}: {
    state: RestartState;
    setState: (next: RestartState) => void;
}) {
    const cancelledRef = useRef(false);
    const resetTimerRef = useRef<number | null>(null);

    useEffect(() => {
        cancelledRef.current = false;

        return () => {
            cancelledRef.current = true;
            if (resetTimerRef.current !== null) {
                window.clearTimeout(resetTimerRef.current);
            }
        };
    }, []);

    const sleep = (ms: number) =>
        new Promise<void>((resolve) => {
            window.setTimeout(resolve, ms);
        });

    const restart = async () => {
        if (state.status === 'busy') {
            return;
        }
        if (resetTimerRef.current !== null) {
            window.clearTimeout(resetTimerRef.current);
            resetTimerRef.current = null;
        }

        setState({ status: 'busy' });
        const deadline = Date.now() + POLL_TIMEOUT_MS;

        try {
            await sendJson<{ ok: boolean }>('POST', '/dev/restart-api');
        } catch (err) {
            if (!cancelledRef.current) {
                setState({
                    status: 'error',
                    message:
                        err instanceof Error
                            ? err.message
                            : 'API restart failed',
                });
            }

            return;
        }

        await sleep(INITIAL_RELOAD_DELAY_MS);

        while (!cancelledRef.current && Date.now() < deadline) {
            try {
                const health = await sendJson<{ ok: boolean }>(
                    'GET',
                    '/dev/api-health',
                );
                if (health.ok) {
                    if (!cancelledRef.current) {
                        setState({ status: 'ok', message: 'API restarted' });
                        resetTimerRef.current = window.setTimeout(() => {
                            if (!cancelledRef.current) {
                                setState({ status: 'idle' });
                            }
                        }, OK_DISPLAY_MS);
                    }

                    return;
                }
            } catch {
                // Keep polling until deadline while uvicorn restarts.
            }

            await sleep(POLL_INTERVAL_MS);
        }

        if (!cancelledRef.current) {
            setState({ status: 'error', message: 'API did not come back' });
        }
    };

    return (
        <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 shrink-0 gap-1 px-2 text-[11px] group-data-[collapsible=icon]:hidden"
            disabled={state.status === 'busy'}
            onClick={() => void restart()}
            title="TEMPORARY dev tool: restart the local Python API"
        >
            {state.status === 'busy' ? (
                <Spinner className="size-3" />
            ) : (
                <RefreshCw className="size-3" />
            )}
            Restart API
        </Button>
    );
}

export function NavUser() {
    const { auth, devApiRestart } = usePage().props;
    const { state } = useSidebar();
    const isMobile = useIsMobile();
    const [restartState, setRestartState] = useState<RestartState>({
        status: 'idle',
    });

    if (!auth.user) {
        return null;
    }

    return (
        <SidebarMenu>
            <SidebarMenuItem>
                <div className="flex flex-col gap-1">
                    <div className="flex items-center gap-1.5">
                        <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                                <SidebarMenuButton
                                    size="lg"
                                    className="group min-w-0 flex-1 text-sidebar-accent-foreground data-[state=open]:bg-sidebar-accent"
                                    data-test="sidebar-menu-button"
                                >
                                    <UserInfo user={auth.user} />
                                    <ChevronsUpDown className="ml-auto size-4 shrink-0" />
                                </SidebarMenuButton>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent
                                className="w-(--radix-dropdown-menu-trigger-width) min-w-56 rounded-lg"
                                align="end"
                                side={
                                    isMobile
                                        ? 'bottom'
                                        : state === 'collapsed'
                                          ? 'left'
                                          : 'bottom'
                                }
                            >
                                <UserMenuContent user={auth.user} />
                            </DropdownMenuContent>
                        </DropdownMenu>
                        {devApiRestart && (
                            <DevRestartApiButton
                                state={restartState}
                                setState={setRestartState}
                            />
                        )}
                    </div>
                    {devApiRestart && restartState.status === 'ok' && (
                        <p className="px-2 text-[11px] leading-snug font-medium text-emerald-600 group-data-[collapsible=icon]:hidden dark:text-success">
                            {restartState.message}
                        </p>
                    )}
                    {devApiRestart && restartState.status === 'error' && (
                        <p className="px-2 text-[11px] leading-snug font-medium text-destructive-text group-data-[collapsible=icon]:hidden">
                            {restartState.message}
                        </p>
                    )}
                </div>
            </SidebarMenuItem>
        </SidebarMenu>
    );
}
