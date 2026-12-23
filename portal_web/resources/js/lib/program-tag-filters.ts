export type ShowFilter = 'all' | 'live' | 'offline' | 'logged';

export type FilterableTag = {
    extra?: boolean;
    logged?: boolean;
    note?: string;
    units?: string;
    used_in?: { count: number } | null;
};

export type TagFilterState = {
    show: ShowFilter;
    inProgramOnly: boolean;
    usedOnly: boolean;
    noteOnly: boolean;
};

export type ProgramTagCounts = {
    liveInProgram: number;
    offlineInProgram: number;
    notInTagList: number;
};

/**
 * Compute the three comparison counts from the loaded rows:
 * - liveInProgram: program tags (!extra) with a live value right now
 * - offlineInProgram: program tags (!extra) with no live value right now
 * - notInTagList: extra rows logged to battleship but missing from the program's tag list
 */
export function programTagCounts(
    tags: readonly FilterableTag[],
    values: readonly (unknown | null)[],
): ProgramTagCounts {
    let liveInProgram = 0;
    let offlineInProgram = 0;
    let notInTagList = 0;

    for (let i = 0; i < tags.length; i++) {
        if (tags[i].extra) {
            notInTagList += 1;
        } else if (values[i] !== null && values[i] !== undefined) {
            liveInProgram += 1;
        } else {
            offlineInProgram += 1;
        }
    }

    return { liveInProgram, offlineInProgram, notInTagList };
}

/** Whether a single tag row matches the active filter chips. */
export function matchesTagFilters(
    tag: FilterableTag,
    isLive: boolean,
    filters: TagFilterState,
): boolean {
    if (filters.inProgramOnly && tag.extra) {
        return false;
    }
    if (filters.usedOnly && (tag.used_in?.count ?? 0) <= 0) {
        return false;
    }
    if (filters.noteOnly && !tag.note && !tag.units) {
        return false;
    }
    switch (filters.show) {
        case 'live':
            return isLive;
        case 'offline':
            return !isLive && !tag.extra;
        case 'logged':
            return Boolean(tag.logged);
        default:
            return true;
    }
}
