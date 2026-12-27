# Impact Free

**Break objects where they get hit, in Blender.**

![A ball goes through a wall. Only the hit area breaks, the rest of the wall stays up.](images/wall.gif)

Pick an animated object that hits. Select what breaks. Click Break.

Impact Free finds the contact, cuts concrete pieces around it, simulates their fall and bakes it to plain keyframes. By default, pieces that still have support stay in place and the others fall. Your original mesh is kept.

## Install

You need Blender 5.2 or later. Tested on Windows with Blender 5.2.2. Mac and Linux are not tested yet: if you try, please [tell me how it went](../../issues/new/choose).

1. Download `impact_free-0.9.3.zip` from [Releases](../../releases/latest). The green **Code** button gives the source, not the add-on.
2. In Blender: **Edit > Preferences > Get Extensions**, arrow at the top right, **Install from Disk**, then pick the zip.

The wall scene shown above and a short PDF guide are free on [Gumroad](https://fabianplay.gumroad.com/l/impact-free?utm_campaign=impact&utm_medium=referral&utm_source=github) (set the price to 0).

Or build the same zip from this repository:

```
blender --command extension build --source-dir impact_free
```

## Use

![The Impact Free panel in the 3D Viewport](images/panel.jpg)

1. Animate a rigid mesh that hits: a ball, a hammer, a cat's paw.
2. In the 3D Viewport, press **N**, open the **Impact Free** tab and pick that mesh as **Hitter**.
3. In Object Mode, select the object to break.
4. Click **Break 1 object**, then play the animation.

The trash icon removes the break and shows your original again.

| Setting | What it does |
|---|---|
| Pieces | How many to aim for, up to 30. Curved or hollow shapes can give a few more |
| Reach | How far the damage spreads around the hit |
| Held by | Base (stands on the ground), Frame (fixed on its edges) or Nothing (shatters entirely) |
| Floor | Automatic, at a chosen height, or none |
| Obstacles | A collection of objects the pieces bounce on |
| Seed | Change it to get another break |

## Limits

- One object at a time, one break per object, concrete only.
- The object to break must be a closed volume.
- Rigid objects only. Shapes that deform or change scale during the animation are not supported.
- The object to break cannot have animated visibility or NLA tracks.
- The hitter follows its own animation. It is not slowed down.
- The whole frame range of the scene is used. It needs at least three frames.

No internet access, no external files.

## By hand, without this add-on

The same wall can be broken with Cell Fracture and rigid bodies. The full method is in [this four-minute tutorial](https://youtu.be/i2gw0X1vYzs).

## Report a problem

[Open an issue](../../issues/new/choose) with your Blender version and, if you can, a small file that shows the problem. Unusual shapes, thin objects and very fast hits are the most useful reports.

## License

[GPL-3.0-or-later](LICENSE). Developed with AI assistance.

There is also a [paid version](https://fabianplay.gumroad.com/l/impact?utm_campaign=impact&utm_medium=referral&utm_source=github) with more pieces, glass, wood, dust, several objects per click and .glb export.
