// The block registry: panel block type -> the platform component that draws it. Apps never ship
// UI code; adding a type here is a reviewed platform change. Any type not listed (including the
// parsed-but-not-yet-shipped preview, record, recordings, arm, mirror-view, upload, settings and
// action) draws the quiet "not available" placeholder.
import type { ComponentType } from 'react';
import { GalleryBlock } from './GalleryBlock';
import { MediaGridBlock } from './MediaGridBlock';
import { NowPlayingBlock } from './NowPlayingBlock';
import type { BlockProps } from './types';
import { UnavailableBlock } from './UnavailableBlock';

const BLOCKS: Readonly<Record<string, ComponentType<BlockProps>>> = {
  'media-grid': MediaGridBlock,
  gallery: GalleryBlock,
  'now-playing': NowPlayingBlock,
};

export function blockFor(type: string): ComponentType<BlockProps> {
  return Object.hasOwn(BLOCKS, type) ? (BLOCKS[type] ?? UnavailableBlock) : UnavailableBlock;
}
