# EasyTime V1 - Innovus collection exporter.
#
# This script reads timing objects, not formatted report text.  It exports:
#   <output_dir>/innovus_paths.csv
#   <output_dir>/innovus_points.csv
#   <output_dir>/easytime_meta.csv

proc easytime_csv_escape {value} {
    set text "$value"
    regsub -all {"} $text {""} text
    return "\"${text}\""
}

proc easytime_write_csv_row {channel values} {
    set escaped {}
    foreach value $values {
        lappend escaped [easytime_csv_escape $value]
    }
    puts $channel [join $escaped ","]
}

proc easytime_safe_property {object property {default_value ""}} {
    if {$object eq ""} {
        return $default_value
    }
    if {[catch {get_property $object $property} value]} {
        return $default_value
    }
    if {$value eq "" || $value eq "NA"} {
        return $default_value
    }
    return $value
}

proc easytime_first_property {object properties {default_value ""}} {
    foreach property $properties {
        set value [easytime_safe_property $object $property ""]
        if {$value ne ""} {
            return $value
        }
    }
    return $default_value
}

proc easytime_safe_object_name {object {default_value ""}} {
    if {$object eq ""} {
        return $default_value
    }
    if {[catch {get_object_name $object} value]} {
        return $default_value
    }
    if {$value eq ""} {
        return $default_value
    }
    return $value
}

proc easytime_object_or_value_name {value {default_value ""}} {
    if {$value eq ""} {
        return $default_value
    }
    set object_name [easytime_safe_object_name $value ""]
    if {$object_name ne ""} {
        return $object_name
    }
    return "$value"
}

proc easytime_collection_size {collection} {
    if {$collection eq ""} {
        return 0
    }
    if {[catch {sizeof_collection $collection} size]} {
        return 0
    }
    return $size
}

proc easytime_first_collection_property {object candidates} {
    foreach property $candidates {
        set collection [easytime_safe_property $object $property ""]
        if {[easytime_collection_size $collection] > 0} {
            return [list $property $collection]
        }
    }
    return [list "" ""]
}

proc easytime_clock_info {path property_name} {
    set clock_object [easytime_safe_property $path $property_name ""]
    if {$clock_object eq ""} {
        return [list "" ""]
    }
    return [list \
        [easytime_safe_object_name $clock_object ""] \
        [easytime_safe_property $clock_object period ""]]
}

proc easytime_check_type {path requested_type} {
    set explicit [easytime_safe_property $path check_type ""]
    if {$explicit ne ""} {
        return [string tolower $explicit]
    }
    if {[easytime_safe_property $path recovery ""] ne ""} { return "recovery" }
    if {[easytime_safe_property $path removal ""] ne ""}  { return "removal" }
    if {[easytime_safe_property $path setup ""] ne ""}    { return "setup" }
    if {[easytime_safe_property $path hold ""] ne ""}     { return "hold" }
    switch -- [string tolower $requested_type] {
        "late"  { return "setup" }
        "early" { return "hold" }
        ""      { return "other" }
        default { return [string tolower $requested_type] }
    }
}

proc easytime_point_values {path_id point_index section point begin_name end_name} {
    set point_object [easytime_safe_property $point object ""]
    set object_name [easytime_safe_object_name $point_object ""]
    set object_type [easytime_safe_property $point_object object_type ""]

    set cell_object [easytime_safe_property $point_object cell ""]
    set instance_name [easytime_safe_object_name $cell_object ""]
    if {$instance_name eq "" && $object_name ne ""} {
        set slash_index [string last "/" $object_name]
        if {$slash_index > 0} {
            set instance_name [string range $object_name 0 [expr {$slash_index - 1}]]
        }
    }

    set cell_name [easytime_safe_property $point cell_name ""]
    if {$cell_name eq ""} {
        set cell_name [easytime_first_property $cell_object [list ref_name base_name name] ""]
    }

    set arc_value [easytime_first_property $point [list arc timing_arc] ""]
    set arc_name [easytime_object_or_value_name $arc_value ""]
    set transition [easytime_first_property $point [list transition_type transition] ""]
    set fanout [easytime_first_property $point [list fanout number_of_fanout] ""]
    if {$fanout eq ""} {
        set fanout [easytime_first_property $point_object [list fanout number_of_fanout] ""]
    }
    set load [easytime_first_property $point [list load capacitance] ""]
    if {$load eq ""} {
        set load [easytime_first_property $point_object [list load capacitance] ""]
    }

    set location [easytime_safe_property $point_object location ""]
    if {$location eq ""} {
        set location [easytime_safe_property $cell_object location ""]
    }
    set x ""
    set y ""
    if {[llength $location] == 1 && [llength [lindex $location 0]] >= 2} {
        set location [lindex $location 0]
    }
    if {[llength $location] >= 2} {
        set x [lindex $location 0]
        set y [lindex $location 1]
    }

    set is_launch [expr {$begin_name ne "" && $object_name eq $begin_name}]
    set is_end [expr {$end_name ne "" && $object_name eq $end_name}]
    return [list \
        $path_id $point_index $section $object_name $object_type \
        $instance_name $cell_name $arc_name $transition \
        [easytime_safe_property $point delay ""] \
        [easytime_safe_property $point arrival ""] \
        [easytime_safe_property $point slew ""] \
        $fanout $load $x $y $is_launch $is_end]
}

proc easytime_add_check_option {cmd_opts_name requested_type} {
    upvar 1 $cmd_opts_name cmd_opts
    set normalized [string tolower $requested_type]
    switch -- $normalized {
        ""      { return }
        "setup" - "late"  { lappend cmd_opts -late }
        "hold"  - "early" { lappend cmd_opts -early }
        default {
            if {![regexp {^[A-Za-z][A-Za-z0-9_]*$} $normalized]} {
                error "Invalid type_check '$requested_type'"
            }
            # Recovery/removal and other check switches vary by release.  The
            # requested switch is passed through and report_timing validates it.
            lappend cmd_opts "-${normalized}"
        }
    }
}

proc user_easytime_export { {fromPt ""} {toPt ""} {pathGroup ""} {max_paths ""} {output_dir "easytime_export"} {type_check ""} {viol_only 0} {nworst 1} } {
    set c_blue   "\x1b\[1;34m"
    set c_green  "\x1b\[1;32m"
    set c_yellow "\x1b\[1;33m"
    set c_red    "\x1b\[1;31m"
    set c_reset  "\x1b\[0m"

    puts "\t${c_blue}EASYTIME COLLECTION EXPORT V1${c_reset}"
    if {$output_dir eq ""} { set output_dir "easytime_export" }
    if {![string is integer -strict $nworst] || $nworst < 1} {
        puts "${c_red}Error: nworst must be a positive integer.${c_reset}"
        return
    }
    if {$max_paths ne "" && (![string is integer -strict $max_paths] || $max_paths < 1)} {
        puts "${c_red}Error: max_paths must be empty or a positive integer.${c_reset}"
        return
    }
    if {![string is boolean -strict $viol_only]} {
        puts "${c_red}Error: viol_only must be 0/1 or a Tcl boolean.${c_reset}"
        return
    }
    if {[file exists $output_dir] && ![file isdirectory $output_dir]} {
        puts "${c_red}Error: $output_dir exists and is not a directory.${c_reset}"
        return
    }

    set cmd_opts [list -collection -path_type full_clock -nworst $nworst]
    if {$fromPt ne ""}    { lappend cmd_opts -from $fromPt }
    if {$toPt ne ""}      { lappend cmd_opts -to $toPt }
    if {$pathGroup ne ""} { lappend cmd_opts -path_group $pathGroup }
    if {$max_paths ne ""} { lappend cmd_opts -max_paths $max_paths }
    if {[catch {easytime_add_check_option cmd_opts $type_check} option_error]} {
        puts "${c_red}Error: $option_error${c_reset}"
        return
    }

    puts "Info: Collecting timing paths before opening output files."
    if {[catch {eval report_timing $cmd_opts} path_collection]} {
        set first_error $path_collection
        set max_index [lsearch -exact $cmd_opts -max_paths]
        if {$max_index < 0} {
            puts "${c_red}Error: report_timing collection failed.${c_reset}"
            puts $first_error
            return
        }
        set fallback_opts $cmd_opts
        lset fallback_opts $max_index -max_path
        puts "${c_yellow}Warning: -max_paths failed; retrying with -max_path.${c_reset}"
        if {[catch {eval report_timing $fallback_opts} path_collection]} {
            puts "${c_red}Error: report_timing failed with both max-path spellings.${c_reset}"
            puts "First attempt: $first_error"
            puts "Fallback attempt: $path_collection"
            return
        }
    }

    file mkdir $output_dir
    set paths_file [file join $output_dir "innovus_paths.csv"]
    set points_file [file join $output_dir "innovus_points.csv"]
    set meta_file [file join $output_dir "easytime_meta.csv"]
    set paths_tmp "${paths_file}.tmp"
    set points_tmp "${points_file}.tmp"
    set meta_tmp "${meta_file}.tmp"
    file delete -force -- $paths_tmp $points_tmp $meta_tmp

    set path_channel ""
    set point_channel ""
    set selected_count 0
    set exported_count 0
    set skipped_nonviolating 0
    set skipped_invalid_slack 0
    set paths_without_points 0
    set capture_paths_available 0
    set capture_property_names {}

    set export_code [catch {
        set path_channel [open $paths_tmp w]
        set point_channel [open $points_tmp w]
        easytime_write_csv_row $path_channel [list \
            Path_ID Slack Status Path_Group Check_Type Begin_Point End_Point \
            Arrival Required_Time CPPR_Adjustment Clock_Uncertainty \
            Setup_Time Hold_Time Recovery_Time Removal_Time Skew \
            Applied_Exception_Type View Launch_Clock Launch_Clock_Period \
            Capture_Clock Capture_Clock_Period Phase_Shift External_Delay \
            Launching_Input_Delay Common_Point Capture_Points_Available Point_Count]
        easytime_write_csv_row $point_channel [list \
            Path_ID Point_Index Section Object_Name Object_Type Instance_Name \
            Cell_Name Arc Transition_Type Delay Arrival Slew Fanout Load X Y \
            Is_Launch_Point Is_End_Point]

        foreach_in_collection path $path_collection {
            incr selected_count
            set slack [easytime_safe_property $path slack ""]
            if {$slack eq "" || ![string is double -strict $slack]} {
                incr skipped_invalid_slack
                continue
            }
            if {$viol_only && $slack >= 0} {
                incr skipped_nonviolating
                continue
            }

            set main_points [easytime_safe_property $path timing_points ""]
            set main_size [easytime_collection_size $main_points]
            if {$main_size == 0} { incr paths_without_points }

            set launch_object [easytime_safe_property $path launching_point ""]
            set begin_name [easytime_safe_object_name $launch_object ""]
            set end_object [easytime_safe_property $path endpoint ""]
            if {$end_object eq ""} {
                set end_object [easytime_safe_property $path capturing_point ""]
            }
            set end_name [easytime_safe_object_name $end_object ""]
            if {$end_name eq "" && $main_size > 0} {
                set last_point [index_collection $main_points [expr {$main_size - 1}]]
                set end_name [easytime_safe_object_name \
                    [easytime_safe_property $last_point object ""] ""]
            }

            set launch_index -1
            set end_index -1
            for {set index 0} {$index < $main_size} {incr index} {
                set point [index_collection $main_points $index]
                set point_name [easytime_safe_object_name \
                    [easytime_safe_property $point object ""] ""]
                if {$launch_index < 0 && $begin_name ne "" && $point_name eq $begin_name} {
                    set launch_index $index
                }
                if {$end_name ne "" && $point_name eq $end_name} {
                    set end_index $index
                }
            }
            # Some releases expose capturing_point as the capture clock pin,
            # not the checked data pin.  The final main timing point is the
            # reliable endpoint fallback for the detailed path.
            if {$end_index < 0 && $main_size > 0} {
                set end_index [expr {$main_size - 1}]
                set last_point [index_collection $main_points $end_index]
                set end_name [easytime_safe_object_name \
                    [easytime_safe_property $last_point object ""] $end_name]
            }

            set capture_result [easytime_first_collection_property $path [list \
                capturing_clock_points capture_clock_points \
                other_end_timing_points other_end_points]]
            set capture_property [lindex $capture_result 0]
            set capture_points [lindex $capture_result 1]
            set capture_size [easytime_collection_size $capture_points]
            set capture_available [expr {$capture_size > 0}]
            if {$capture_available} {
                incr capture_paths_available
                if {[lsearch -exact $capture_property_names $capture_property] < 0} {
                    lappend capture_property_names $capture_property
                }
            }

            set group_object [easytime_safe_property $path path_group ""]
            set common_object [easytime_first_property $path [list common_point cppr_common_point] ""]
            set launch_info [easytime_clock_info $path launching_clock]
            set capture_info [easytime_clock_info $path capturing_clock]
            set check_type [easytime_check_type $path $type_check]
            set status [expr {$slack < 0 ? "VIOLATED" : "MET"}]

            incr exported_count
            set path_id $exported_count
            set total_point_count [expr {$main_size + $capture_size}]
            easytime_write_csv_row $path_channel [list \
                $path_id $slack $status \
                [easytime_safe_object_name $group_object ""] $check_type \
                $begin_name $end_name \
                [easytime_safe_property $path arrival ""] \
                [easytime_safe_property $path required_time ""] \
                [easytime_safe_property $path cppr_adjustment ""] \
                [easytime_safe_property $path clock_uncertainty ""] \
                [easytime_safe_property $path setup ""] \
                [easytime_safe_property $path hold ""] \
                [easytime_safe_property $path recovery ""] \
                [easytime_safe_property $path removal ""] \
                [easytime_safe_property $path skew ""] \
                [easytime_safe_property $path applied_exception_type ""] \
                [easytime_safe_property $path view_name ""] \
                [lindex $launch_info 0] [lindex $launch_info 1] \
                [lindex $capture_info 0] [lindex $capture_info 1] \
                [easytime_safe_property $path phase_shift ""] \
                [easytime_safe_property $path external_delay ""] \
                [easytime_safe_property $path launching_input_delay ""] \
                [easytime_object_or_value_name $common_object ""] \
                $capture_available $total_point_count]

            set output_index 0
            for {set index 0} {$index < $main_size} {incr index} {
                set section "data_path"
                if {$launch_index >= 0 && $index < $launch_index} {
                    set section "launch_clock"
                } elseif {$launch_index >= 0 && $index == $launch_index} {
                    set section "beginpoint"
                } elseif {$end_index >= 0 && $index == $end_index} {
                    set section "endpoint"
                } elseif {$end_index >= 0 && $index > $end_index} {
                    set section "capture_clock"
                }
                set point [index_collection $main_points $index]
                easytime_write_csv_row $point_channel \
                    [easytime_point_values $path_id $output_index $section \
                        $point $begin_name $end_name]
                incr output_index
            }

            for {set index 0} {$index < $capture_size} {incr index} {
                set point [index_collection $capture_points $index]
                easytime_write_csv_row $point_channel \
                    [easytime_point_values $path_id $output_index "capture_clock" \
                        $point $begin_name $end_name]
                incr output_index
            }
        }
    } export_error]

    if {$path_channel ne ""} { catch {close $path_channel} }
    if {$point_channel ne ""} { catch {close $point_channel} }
    if {$export_code != 0} {
        file delete -force -- $paths_tmp $points_tmp $meta_tmp
        puts "${c_red}Error: CSV export failed; final files were not changed.${c_reset}"
        puts $export_error
        return
    }

    if {[catch {
        set meta_channel [open $meta_tmp w]
        easytime_write_csv_row $meta_channel [list Key Value]
        easytime_write_csv_row $meta_channel [list schema_version 1]
        easytime_write_csv_row $meta_channel [list source Innovus]
        easytime_write_csv_row $meta_channel [list selected_paths $selected_count]
        easytime_write_csv_row $meta_channel [list exported_paths $exported_count]
        easytime_write_csv_row $meta_channel [list capture_paths_available $capture_paths_available]
        easytime_write_csv_row $meta_channel [list capture_collection_properties [join $capture_property_names ";"]]
        close $meta_channel
    } meta_error]} {
        catch {close $meta_channel}
        file delete -force -- $paths_tmp $points_tmp $meta_tmp
        puts "${c_red}Error: metadata export failed; final files were not changed.${c_reset}"
        puts $meta_error
        return
    }

    file rename -force -- $paths_tmp $paths_file
    file rename -force -- $points_tmp $points_file
    file rename -force -- $meta_tmp $meta_file

    puts "${c_green}EasyTime export completed.${c_reset}"
    puts "  Selected paths          : $selected_count"
    puts "  Exported paths          : $exported_count"
    puts "  Skipped non-violating   : $skipped_nonviolating"
    puts "  Skipped invalid slack   : $skipped_invalid_slack"
    puts "  Paths without points    : $paths_without_points"
    puts "  Capture paths available : $capture_paths_available"
    if {$capture_paths_available == 0} {
        puts "${c_yellow}Note: this Innovus release did not expose a recognized capture-clock point collection.${c_reset}"
        puts "      Header capture-clock data is still exported; no timing-report text parsing is used."
    }
    puts "  Output directory        : $output_dir"
    puts ""
    puts "Next: python3 easytime.py --import-dir $output_dir --database easytime.db"
}

puts "\tLoaded: user_easytime_export from innovus_export_easytime.tcl"
