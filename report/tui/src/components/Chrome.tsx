import React from 'react';
import { Box, Text } from 'ink';
import type { Theme } from '../theme.js';

export function Header({ lines, theme }: { lines: string[]; theme: Theme }) {
  return (
    <Box
      flexDirection="column"
      borderStyle="single"
      borderTop={false}
      borderLeft={false}
      borderRight={false}
      borderColor={theme.colors.border}
      paddingX={1}
      width="100%"
    >
      {lines.map((text, index) => (
        <Text
          key={index}
          color={index === 0 ? theme.colors.accent : theme.colors.secondary}
          bold={index === 0}
        >
          {text}
        </Text>
      ))}
    </Box>
  );
}

export function StatusBar({
  left,
  right,
  theme,
}: {
  left: string;
  right: string;
  theme: Theme;
}) {
  return (
    <Box justifyContent="space-between" paddingX={1} width="100%">
      <Text color={theme.colors.secondary}>{left}</Text>
      <Text color={theme.colors.muted}>{right}</Text>
    </Box>
  );
}

export function Overlay({
  title,
  width,
  theme,
  children,
  footer,
}: {
  title: string;
  width: number;
  theme: Theme;
  children: React.ReactNode;
  footer?: string;
}) {
  return (
    <Box
      flexDirection="column"
      borderStyle="single"
      borderColor={theme.colors.border}
      backgroundColor={theme.colors.surface}
      paddingX={2}
      width={Math.min(Math.max(36, width - 4), 86)}
    >
      <Text color={theme.colors.heading} bold>
        {title}
      </Text>
      {children}
      {footer ? <Text color={theme.colors.muted}>{footer}</Text> : null}
    </Box>
  );
}
