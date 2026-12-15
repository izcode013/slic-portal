import {
    Anchor,
    Cog,
    Cpu,
    Droplet,
    Flame,
    Gauge,
    HardHat,
    Shield,
    Wrench,
    Zap,
    type LucideIcon,
} from 'lucide-react';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { useInitials } from '@/hooks/use-initials';
import { cn } from '@/lib/utils';
import type { User } from '@/types';

export const PROFILE_ICONS: {
    id: string;
    label: string;
    icon: LucideIcon;
    className: string;
}[] = [
    {
        id: 'hardhat',
        label: 'Hard hat',
        icon: HardHat,
        className:
            'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200',
    },
    {
        id: 'wrench',
        label: 'Wrench',
        icon: Wrench,
        className:
            'bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-100',
    },
    {
        id: 'gauge',
        label: 'Gauge',
        icon: Gauge,
        className: 'bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-200',
    },
    {
        id: 'droplet',
        label: 'Droplet',
        icon: Droplet,
        className:
            'bg-cyan-100 text-cyan-800 dark:bg-cyan-950 dark:text-cyan-200',
    },
    {
        id: 'cog',
        label: 'Cog',
        icon: Cog,
        className:
            'bg-zinc-200 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-100',
    },
    {
        id: 'zap',
        label: 'Bolt',
        icon: Zap,
        className:
            'bg-yellow-100 text-yellow-800 dark:bg-yellow-950 dark:text-yellow-200',
    },
    {
        id: 'flame',
        label: 'Flame',
        icon: Flame,
        className:
            'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-200',
    },
    {
        id: 'shield',
        label: 'Shield',
        icon: Shield,
        className:
            'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
    },
    {
        id: 'cpu',
        label: 'PLC',
        icon: Cpu,
        className:
            'bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-200',
    },
    {
        id: 'anchor',
        label: 'Anchor',
        icon: Anchor,
        className:
            'bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200',
    },
];

export function profileIcon(avatar?: string | null) {
    if (!avatar?.startsWith('icon:')) {
        return null;
    }

    return PROFILE_ICONS.find((icon) => icon.id === avatar.slice(5)) ?? null;
}

export function photoSrc(
    user: Pick<User, 'id' | 'avatar' | 'updated_at'>,
): string | undefined {
    if (user.avatar !== 'photo') {
        return undefined;
    }

    return `/avatars/${user.id}?v=${encodeURIComponent(user.updated_at ?? '')}`;
}

export function UserAvatar({
    user,
    className,
}: {
    user: Pick<User, 'id' | 'name' | 'avatar' | 'updated_at'>;
    className?: string;
}) {
    const getInitials = useInitials();
    const icon = profileIcon(user.avatar);
    const Icon = icon?.icon;

    return (
        <Avatar className={cn('overflow-hidden rounded-full', className)}>
            {Icon ? (
                <AvatarFallback className={cn('rounded-full', icon.className)}>
                    <Icon className="size-1/2" />
                </AvatarFallback>
            ) : (
                <>
                    <AvatarImage src={photoSrc(user)} alt={user.name} />
                    <AvatarFallback className="rounded-full bg-neutral-200 text-black dark:bg-neutral-700 dark:text-white">
                        {getInitials(user.name)}
                    </AvatarFallback>
                </>
            )}
        </Avatar>
    );
}
