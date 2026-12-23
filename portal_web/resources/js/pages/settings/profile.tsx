import { Form, Head, router, usePage } from '@inertiajs/react';
import { Upload } from 'lucide-react';
import { useRef, useState } from 'react';
import ProfileController from '@/actions/App/Http/Controllers/Settings/ProfileController';
import DeleteUser from '@/components/delete-user';
import Heading from '@/components/heading';
import InputError from '@/components/input-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Spinner } from '@/components/ui/spinner';
import {
    PROFILE_ICONS,
    UserAvatar,
    profileIcon,
} from '@/components/user-avatar';
import { cn } from '@/lib/utils';
import { edit } from '@/routes/profile';
import type { Auth } from '@/types';

type PageProps = {
    auth: Auth;
};

export default function Profile() {
    const { auth } = usePage<PageProps>().props;
    const fileRef = useRef<HTMLInputElement>(null);
    const [saving, setSaving] = useState<'icon' | 'photo' | null>(null);
    const [photoError, setPhotoError] = useState<string | null>(null);
    const chosen = profileIcon(auth.user.avatar);

    function saveAvatar(data: { icon?: string; photo?: File }) {
        setPhotoError(null);
        setSaving(data.photo ? 'photo' : 'icon');
        router.post('/settings/profile/avatar', data, {
            forceFormData: Boolean(data.photo),
            preserveScroll: true,
            onError: (errors) => {
                setPhotoError(
                    errors.photo ||
                        errors.icon ||
                        'Could not update the photo.',
                );
            },
            onFinish: () => setSaving(null),
        });
    }

    return (
        <>
            <Head title="Profile settings" />

            <h1 className="sr-only">Profile settings</h1>

            <div className="space-y-6">
                <Heading
                    variant="small"
                    title="Profile"
                    description="Update your name, email address, and photo."
                />

                <div className="space-y-4">
                    <div className="flex items-center gap-4">
                        <UserAvatar user={auth.user} className="size-16" />
                        <div className="space-y-2">
                            <Button
                                type="button"
                                variant="outline"
                                disabled={saving !== null}
                                onClick={() => fileRef.current?.click()}
                            >
                                {saving === 'photo' ? <Spinner /> : <Upload />}
                                Upload a photo
                            </Button>
                            <input
                                ref={fileRef}
                                type="file"
                                accept="image/jpeg,image/png,image/webp,image/gif"
                                className="hidden"
                                onChange={(e) => {
                                    const file = e.target.files?.[0];
                                    e.target.value = '';
                                    if (!file) {
                                        return;
                                    }
                                    if (file.size > 2 * 1024 * 1024) {
                                        setPhotoError(
                                            'That photo is larger than 2 MB.',
                                        );
                                        return;
                                    }
                                    saveAvatar({ photo: file });
                                }}
                            />
                            <p className="text-xs text-muted-foreground">
                                JPG, PNG, WEBP, or GIF. Up to 2 MB.
                            </p>
                        </div>
                    </div>

                    <div className="space-y-2">
                        <p className="text-sm font-medium">Or pick an icon</p>
                        <div className="flex flex-wrap gap-3">
                            {PROFILE_ICONS.map((icon) => {
                                const Icon = icon.icon;
                                const selected = chosen?.id === icon.id;

                                return (
                                    <button
                                        key={icon.id}
                                        type="button"
                                        aria-label={icon.label}
                                        aria-pressed={selected}
                                        disabled={saving !== null}
                                        onClick={() =>
                                            saveAvatar({ icon: icon.id })
                                        }
                                        className={cn(
                                            'flex size-16 items-center justify-center rounded-full transition-shadow disabled:opacity-50',
                                            icon.className,
                                            selected
                                                ? 'ring-2 ring-primary ring-offset-2 ring-offset-background'
                                                : 'hover:ring-2 hover:ring-ring/40',
                                        )}
                                    >
                                        <Icon className="size-8" />
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                    {photoError && (
                        <p className="text-sm text-destructive-text">
                            {photoError}
                        </p>
                    )}
                </div>

                <Form
                    {...ProfileController.update.form()}
                    options={{
                        preserveScroll: true,
                    }}
                    className="space-y-6"
                >
                    {({ processing, errors }) => (
                        <>
                            <div className="grid gap-2">
                                <Label htmlFor="name">Name</Label>

                                <Input
                                    id="name"
                                    className="mt-1 block w-full"
                                    defaultValue={auth.user.name}
                                    name="name"
                                    required
                                    autoComplete="name"
                                    placeholder="Full name"
                                />

                                <InputError
                                    className="mt-2"
                                    message={errors.name}
                                />
                            </div>

                            <div className="grid gap-2">
                                <Label htmlFor="email">
                                    Email address{' '}
                                    <span className="text-muted-foreground">
                                        (optional, for password resets)
                                    </span>
                                </Label>

                                <Input
                                    id="email"
                                    type="email"
                                    className="mt-1 block w-full"
                                    defaultValue={auth.user.email ?? ''}
                                    name="email"
                                    autoComplete="email"
                                    placeholder="Email address"
                                />
                                <p className="text-xs text-muted-foreground">
                                    You sign in as{' '}
                                    <span className="font-medium text-foreground">
                                        {auth.user.username}
                                    </span>{' '}
                                    ({auth.user.role}).
                                </p>

                                <InputError
                                    className="mt-2"
                                    message={errors.email}
                                />
                            </div>

                            <div className="flex items-center gap-4">
                                <Button
                                    disabled={processing}
                                    data-test="update-profile-button"
                                >
                                    Save
                                </Button>
                            </div>
                        </>
                    )}
                </Form>
            </div>

            <DeleteUser />
        </>
    );
}

Profile.layout = {
    breadcrumbs: [
        { title: 'Settings', href: '/settings/profile' },
        {
            title: 'Profile',
            href: edit(),
        },
    ],
};
