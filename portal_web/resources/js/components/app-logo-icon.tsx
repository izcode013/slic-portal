import type { ImgHTMLAttributes } from 'react';
import { cn } from '@/lib/utils';

export default function AppLogoIcon({
    className,
    alt = 'SLIC Portal',
    ...props
}: ImgHTMLAttributes<HTMLImageElement>) {
    return (
        <img
            src="/slicbot-icon.png"
            alt={alt}
            className={cn('object-contain', className)}
            {...props}
        />
    );
}
