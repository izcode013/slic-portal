import { cn } from '@/lib/utils';

export function StatusDot({
    online,
    className,
}: {
    online: boolean;
    className?: string;
}) {
    return (
        <span
            aria-label={online ? 'Online' : 'Offline'}
            className={cn(
                'inline-block size-2 shrink-0 rounded-full',
                online
                    ? 'bg-emerald-500 shadow-[0_0_0_3px] shadow-emerald-500/20 dark:bg-success dark:shadow-success/20'
                    : 'bg-muted-foreground/40',
                className,
            )}
        />
    );
}
