import { Link, usePage } from '@inertiajs/react';
import { ChevronRight } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import AppLogo from '@/components/app-logo';
import { NavUser } from '@/components/nav-user';
import { StatusDot } from '@/components/status-dot';
import {
    Collapsible,
    CollapsibleContent,
    CollapsibleTrigger,
} from '@/components/ui/collapsible';
import {
    Sidebar,
    SidebarContent,
    SidebarFooter,
    SidebarGroup,
    SidebarGroupContent,
    SidebarHeader,
    SidebarInput,
    SidebarMenu,
    SidebarMenuAction,
    SidebarMenuBadge,
    SidebarMenuButton,
    SidebarMenuItem,
    SidebarMenuSub,
    SidebarMenuSubButton,
    SidebarMenuSubItem,
    SidebarTrigger,
} from '@/components/ui/sidebar';
import { useCurrentUrl } from '@/hooks/use-current-url';
import { useRigs } from '@/hooks/use-rigs';
import { rigParam } from '@/lib/http';
import { index as rigsIndex, show as rigShow } from '@/routes/rigs';
import type { Rig } from '@/types/portal';

function RigItem({
    rig,
    currentUrl,
    selectedPlc,
}: {
    rig: Rig;
    currentUrl: string;
    selectedPlc: string | null;
}) {
    const param = rigParam(rig.id);
    const active = currentUrl.startsWith(rigShow.url({ rig: param }));
    const [open, setOpen] = useState(active);

    useEffect(() => {
        if (active) {
            setOpen(true);
        }
    }, [active]);

    return (
        <Collapsible asChild open={open} onOpenChange={setOpen}>
            <SidebarMenuItem>
                <SidebarMenuButton asChild isActive={active} className="pr-14">
                    <Link
                        href={rigShow.url({ rig: param, tab: 'overview' })}
                        prefetch
                    >
                        <StatusDot online={rig.plc_online > 0} />
                        <span>{rig.name}</span>
                    </Link>
                </SidebarMenuButton>
                <SidebarMenuBadge className="right-7">
                    {rig.plc_online}/{rig.plc_total}
                </SidebarMenuBadge>
                <CollapsibleTrigger asChild>
                    <SidebarMenuAction
                        aria-label={`${open ? 'Hide' : 'Show'} PLCs for ${rig.name}`}
                        className="data-[state=open]:rotate-90"
                    >
                        <ChevronRight />
                    </SidebarMenuAction>
                </CollapsibleTrigger>
                <CollapsibleContent>
                    <SidebarMenuSub>
                        {rig.plcs.map((plc) => (
                            <SidebarMenuSubItem key={plc.id}>
                                <SidebarMenuSubButton
                                    asChild
                                    isActive={active && selectedPlc === plc.id}
                                >
                                    <Link
                                        href={rigShow.url(
                                            { rig: param, tab: 'plcs' },
                                            { query: { plc: plc.id } },
                                        )}
                                        prefetch
                                    >
                                        <StatusDot online={plc.online} />
                                        <span>{plc.name}</span>
                                    </Link>
                                </SidebarMenuSubButton>
                            </SidebarMenuSubItem>
                        ))}
                        {rig.plcs.length === 0 && (
                            <p className="px-2 py-1 text-xs text-muted-foreground">
                                No PLCs yet.
                            </p>
                        )}
                    </SidebarMenuSub>
                </CollapsibleContent>
            </SidebarMenuItem>
        </Collapsible>
    );
}

export function AppSidebar() {
    const { rigs } = useRigs();
    const { currentUrl } = useCurrentUrl();
    const pageUrl = usePage().url;
    const selectedPlc = new URLSearchParams(pageUrl.split('?')[1] ?? '').get(
        'plc',
    );
    const [query, setQuery] = useState('');

    const shown = useMemo(() => {
        const q = query.trim().toLowerCase();

        return q
            ? rigs.filter(
                  (r) =>
                      r.name.toLowerCase().includes(q) ||
                      r.site.toLowerCase().includes(q),
              )
            : rigs;
    }, [rigs, query]);

    return (
        <Sidebar collapsible="icon" variant="inset">
            <SidebarHeader className="group/logo relative flex-row items-center gap-1">
                <SidebarMenu className="min-w-0 flex-1">
                    <SidebarMenuItem>
                        <SidebarMenuButton
                            size="lg"
                            asChild
                            className="group-data-[collapsible=icon]:group-hover/logo:opacity-0"
                        >
                            <Link href={rigsIndex()} prefetch>
                                <AppLogo />
                            </Link>
                        </SidebarMenuButton>
                    </SidebarMenuItem>
                </SidebarMenu>
                <SidebarTrigger className="hidden shrink-0 group-data-[collapsible=icon]:absolute group-data-[collapsible=icon]:top-2 group-data-[collapsible=icon]:left-2 group-data-[collapsible=icon]:size-8 group-data-[collapsible=icon]:opacity-0 group-data-[collapsible=icon]:group-hover/logo:opacity-100 group-data-[collapsible=icon]:focus-visible:opacity-100 md:inline-flex" />
            </SidebarHeader>

            <SidebarContent>
                <SidebarGroup className="min-h-0 flex-1 px-2 group-data-[collapsible=icon]:hidden">
                    <SidebarInput
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder="Search rigs"
                        className="mb-2"
                    />
                    <SidebarGroupContent className="min-h-0 overflow-y-auto">
                        <SidebarMenu>
                            {shown.map((rig) => (
                                <RigItem
                                    key={rig.id}
                                    rig={rig}
                                    currentUrl={currentUrl}
                                    selectedPlc={selectedPlc}
                                />
                            ))}
                            {shown.length === 0 && (
                                <p className="px-2 py-1 text-xs text-muted-foreground">
                                    {rigs.length
                                        ? 'No rigs match.'
                                        : 'No rigs yet.'}
                                </p>
                            )}
                        </SidebarMenu>
                    </SidebarGroupContent>
                </SidebarGroup>
            </SidebarContent>

            <SidebarFooter>
                <NavUser />
            </SidebarFooter>
        </Sidebar>
    );
}
