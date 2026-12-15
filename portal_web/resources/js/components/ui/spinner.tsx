import { cn } from '@/lib/utils';

function Spinner({
    className,
    ...props
}: React.ComponentProps<'img'>) {
    return (
        <img
            src="/slicbot-icon.png"
            alt=""
            role="status"
            aria-label="Loading"
            className={cn('size-5 animate-spin', className)}
            {...props}
        />
    );
}

export { Spinner };
