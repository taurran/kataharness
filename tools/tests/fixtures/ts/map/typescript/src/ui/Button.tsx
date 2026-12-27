import { memo } from "react";
import { Color } from "../shapes";
import { greet } from "@/util/index";
import { formatOld } from "../legacy.js";
import { missing } from "@/gone";

type Props = { color: Color; label: string };

const Icon = () => <i />;

export const Button = memo(({ color, label }: Props) => (
  <button data-color={color === Color.Red}>
    <Icon />
    {greet(label)} {formatOld(label)} {missing}
  </button>
));

export const MAX_LABEL = 40;
